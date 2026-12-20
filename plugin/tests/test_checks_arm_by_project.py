"""#1469: a ruling's check arms for the project the action acts for, not the
directory it runs in.

`armed_for(cwd, manifest)` compares a directory to each entry's project
root. Which directory is the question this file pins: every host profile
names the key of the payload that holds the PROJECT the action acts for, and
for the hosts that exist today that key is the working directory, so their
behaviour is unchanged. A relay that runs agents in a copy of a checkout
names a key its own host fills.
"""

import ast
import hashlib
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

from daimon_briefing import (checks_runtime, checks_sync, config, refutations,
                             view)
from daimon_briefing.surfaces import Writer

pytestmark = pytest.mark.usefixtures("attended")

PKG = Path(__file__).parents[1] / "daimon_briefing"
HOST_SRC = PKG / "checks_host.py"
RUNTIME_SRC = PKG / "checks_runtime.py"


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ch = _load(HOST_SRC, "_checks_host_1469")

CLEAN = "#!/bin/sh\nexit 0\n"
VIOLATION = "#!/bin/sh\necho 'no em-dash in a public body' >&2\nexit 1\n"
MATCH = "gh pr create"
RELAY = "host-relay"
EXISTING = ["claude-code", "codex", "windsurf"]


def _sha(body):
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _arm(project, *, body=VIOLATION, intent="enforce", subject="public posts"):
    ruling_id = refutations.assert_ruling(
        subject=subject, verdict=f"the rule for {subject} in publishing",
        scope="publishing", evidence=["issue:1469"], channel="cli-agent",
        check={"match": MATCH, "body": body, "intent": intent},
        project_dir=str(project))
    refutations.ratify(ruling_id, channel="ui", check_sha256=_sha(body),
                       project_dir=str(project))
    return ruling_id


def _payload(profile, command, *, cwd, project=None, tool=None):
    """A payload in the shape of this profile's host."""
    payload = {}
    for key, value in ((profile.cwd_key, str(cwd)),):
        payload[key] = value
    if project is not None:
        payload["project_dir"] = str(project)
    cur = payload
    path = profile.command_path
    for step in path[:-1]:
        cur = cur.setdefault(step, {})
    cur[path[-1]] = command
    if profile.tool_names:
        payload["tool_name"] = tool or sorted(profile.tool_names)[0]
    return payload


# ---- pin: the five existing profiles arm by working directory -------------


@pytest.mark.parametrize("host", EXISTING)
def test_an_existing_profile_arms_by_the_working_directory(host, tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    _arm(root, intent="enforce")
    profile = ch.PROFILES[host]
    d = ch.decide(profile, _payload(profile, MATCH, cwd=root))
    assert [r["outcome"] for r in d.rows] == ["violation"]


@pytest.mark.parametrize("host", EXISTING)
def test_an_existing_profile_ignores_a_project_key_it_never_named(
        host, tmp_path):
    """A payload field a profile did not declare is not read: a project named
    under `project_dir` must not re-aim a host whose project is its cwd."""
    root = tmp_path / "project"
    other = tmp_path / "other"
    root.mkdir()
    other.mkdir()
    _arm(root, intent="enforce")
    profile = ch.PROFILES[host]
    d = ch.decide(profile, _payload(profile, MATCH, cwd=other, project=root))
    assert [r["cause"] for r in d.rows] == ["no-match"]


@pytest.mark.parametrize("host", EXISTING)
def test_an_existing_profile_still_falls_back_to_the_process_directory(
        host, tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    _arm(root, intent="enforce")
    monkeypatch.chdir(root)
    profile = ch.PROFILES[host]
    payload = _payload(profile, MATCH, cwd=root)
    del payload[profile.cwd_key]
    d = ch.decide(profile, payload)
    assert [r["outcome"] for r in d.rows] == ["violation"]


# ---- the relay profile ----------------------------------------------------


def test_the_relay_profile_is_the_shape_the_issue_names():
    p = ch.PROFILES[RELAY]
    assert p.host == RELAY
    assert p.event == "tools/call"
    assert p.tool_names == frozenset({"shell"})
    assert p.command_path == ("tool_input", "command")
    assert p.cwd_key == "cwd"
    assert p.project_key == "project_dir"
    assert p.hook_script is False
    assert p.mode_caps == {"enforce": "enforce", "warn": "warn",
                           "record-only": "record-only"}


@pytest.mark.parametrize("host", EXISTING)
def test_every_existing_profile_has_a_hook_script(host):
    assert ch.PROFILES[host].hook_script is True


def test_a_copy_of_the_checkout_arms_the_project_the_payload_names(
        tmp_path, monkeypatch):
    """The reported failure: the working directory is a copy that is never
    inside the project root, so every check was inert and nothing said so."""
    root = tmp_path / "project"
    copy = tmp_path / "relay-copy"
    root.mkdir()
    copy.mkdir()
    ruling_id = _arm(root, intent="enforce")
    monkeypatch.chdir(copy)
    p = ch.PROFILES[RELAY]
    d = ch.decide(p, _payload(p, MATCH, cwd=copy, project=root))
    assert [(r["ruling_id"], r["outcome"], r["mode"]) for r in d.rows] == [
        (ruling_id, "violation", "enforce")]
    assert d.decision == "deny"


def test_the_relay_project_key_missing_arms_nothing_and_says_so(
        tmp_path, monkeypatch):
    """Never a fall back to the working directory for this profile: the
    process directory is exactly the thing that is not the project."""
    root = tmp_path / "project"
    root.mkdir()
    _arm(root, intent="enforce")
    monkeypatch.chdir(root)
    p = ch.PROFILES[RELAY]
    d = ch.decide(p, _payload(p, MATCH, cwd=root))
    assert [(r["cause"], r["outcome"], r["decision_emitted"])
            for r in d.rows] == [("project-unnamed", "", "allow")]
    assert d.decision == "allow"


@pytest.mark.parametrize("value", ["", None, 7, ["x"]])
def test_a_relay_project_key_that_is_not_a_path_arms_nothing(
        value, tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    _arm(root, intent="enforce")
    p = ch.PROFILES[RELAY]
    payload = _payload(p, MATCH, cwd=root)
    payload["project_dir"] = value
    d = ch.decide(p, payload)
    assert [r["cause"] for r in d.rows] == ["project-unnamed"]


def test_the_project_is_never_read_from_the_agents_tool_call(tmp_path):
    """The host fills the project key from its own state. A project named
    inside the tool call is the agent's claim, and an agent that could name
    the project could leave the rulings behind by naming another one."""
    root = tmp_path / "project"
    root.mkdir()
    _arm(root, intent="enforce")
    p = ch.PROFILES[RELAY]
    payload = _payload(p, MATCH, cwd=root)
    payload["tool_input"]["project_dir"] = str(root)
    d = ch.decide(p, payload)
    assert [r["cause"] for r in d.rows] == ["project-unnamed"]


def test_the_profile_docstring_says_who_fills_the_project_key():
    doc = " ".join(ch.Profile.__doc__.split())
    assert "from its own state" in doc
    assert "never from the agent's tool call" in doc


def test_the_project_unnamed_cause_is_a_loggable_cause():
    rt = ch.runtime()
    assert "project-unnamed" in rt.LOG_CAUSES


def test_the_relay_row_survives_the_firing_log_with_its_cause(
        tmp_path, tmp_checkpoint_dir):
    rt = ch.runtime()
    p = ch.PROFILES[RELAY]
    d = ch.decide(p, _payload(p, MATCH, cwd=tmp_path))
    for row in d.rows:
        assert rt.log_firing(row)
    logged = [json.loads(line) for line in
              (config.log_dir() / rt.FIRING_LOG_NAME)
              .read_text(encoding="utf-8").splitlines()]
    assert [r["cause"] for r in logged] == ["project-unnamed"]
    assert [r["host"] for r in logged] == [RELAY]


# ---- Decision.decision is the single source -------------------------------


@pytest.mark.parametrize("host", sorted(ch.PROFILES))
@pytest.mark.parametrize("intent", ["enforce", "warn", "record-only"])
def test_the_emission_is_derived_from_the_decision(host, intent, tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    _arm(root, intent=intent)
    p = ch.PROFILES[host]
    d = ch.decide(p, _payload(p, MATCH, cwd=root, project=root))
    assert d.decision in ch.DECISIONS
    assert (d.stdout, d.stderr, d.exit_code) == tuple(
        ch.encode(p, d.decision, d.text))


@pytest.mark.parametrize("host", sorted(ch.PROFILES))
def test_the_decision_and_its_text_carry_a_failure_to_the_caller(
        host, tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    ruling_id = _arm(root, intent="enforce")
    p = ch.PROFILES[host]
    d = ch.decide(p, _payload(p, MATCH, cwd=root, project=root))
    expect = ch.mode_for(p, "enforce")
    assert d.decision == {"enforce": "deny"}.get(expect, "allow")
    if d.decision == "deny":
        assert ruling_id in d.text
    else:
        assert d.text == ""


def test_decision_is_built_in_one_place_and_never_beside_its_emission():
    """`stdout`, `stderr` and `exit_code` are computed from `decision`
    through one constructor. A second call site is a second answer."""
    tree = ast.parse(HOST_SRC.read_text(encoding="utf-8"))
    owners = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(fn):
            if (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "Decision"):
                owners.append(fn.name)
    assert owners == ["_decided"]


def test_a_crashing_decide_still_carries_a_decision():
    p = ch.PROFILES["claude-code"]
    d = ch.decide(p, {"tool_name": "Bash", "tool_input": {"command": MATCH}},
                  manifest=object(), now=object())
    assert d.decision == "allow" and d.text == ""


# ---- the manifest contract ------------------------------------------------


def _manifest_write_modules():
    """Every module of the package that names the manifest AND writes."""
    found = set()
    for path in sorted(PKG.glob("*.py")) + sorted(PKG.glob("*/*.py")):
        if "_hooks" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        if "MANIFEST_NAME" not in text and "manifest.json" not in text:
            continue
        if any(token in text for token in
               ("_atomic_write(", ".write_text(", ".write_bytes(",
                "os.replace(")):
            found.add(path.relative_to(PKG).as_posix())
    return found


def test_the_manifest_is_written_by_one_module():
    """If this set grows, the contract test below has a new path to cover."""
    writers = _manifest_write_modules()
    # `checks_runtime.py` names the manifest to READ it (load_manifest) and
    # writes the firing-log counter (checks-totals.json), never the manifest.
    assert writers <= {"checks_sync.py", "checks.py", "checks_runtime.py"}
    # `checks.py` writes a scratch body for a dry run and never the manifest.
    text = (PKG / "checks.py").read_text(encoding="utf-8")
    assert "MANIFEST_NAME" not in text and "manifest.json" not in text or \
        "checks.py" not in writers


def _assert_contract(project):
    base = config.checks_dir()
    manifest = checks_runtime.load_manifest(base / "manifest.json")
    assert manifest.reason == ""
    rows = refutations.listing(polarity="ruling", project_dir=str(project))
    ledger = {r["refutation_id"]: r for r in
              view.masked(str(project), "refutations.jsonl", rows)}
    for entry in manifest.entries:
        record = ledger[entry["ruling_id"]]
        assert record["check_lifecycle"] == "armed"
        assert record["as_ratified"] is True
        body = checks_runtime.body_path(entry, base).read_bytes()
        assert hashlib.sha256(body).hexdigest() == entry["sha256"]
        assert entry["sha256"] == record["check"]["sha256"]
    return manifest


def test_a_manifest_entry_is_a_ratified_check_bound_to_its_body_hash(
        tmp_path, tmp_checkpoint_dir):
    root = tmp_path / "project"
    root.mkdir()
    armed = _arm(root, subject="armed one")
    refutations.assert_ruling(
        subject="never ratified", verdict="a candidate", scope="publishing",
        evidence=["issue:1469"], channel="cli-agent",
        check={"match": MATCH, "body": CLEAN, "intent": "warn"},
        project_dir=str(root))
    for writer_path in (
            lambda: checks_sync.sync(str(root), writer=Writer.HUMAN),
            lambda: checks_sync.sync_layers(str(root), writer=Writer.HUMAN)):
        writer_path()
        manifest = _assert_contract(root)
        assert [e["ruling_id"] for e in manifest.entries] == [armed]


# ---- standard library only, loadable by file location ---------------------


@pytest.mark.parametrize("src", [HOST_SRC, RUNTIME_SRC])
def test_the_hook_modules_import_only_the_standard_library(src):
    tree = ast.parse(src.read_text(encoding="utf-8"))
    stdlib = set(sys.stdlib_module_names)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0, ast.dump(node)
            assert node.module.split(".")[0] in stdlib, node.module
        elif isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] in stdlib, alias.name


def test_a_copy_of_the_pair_loads_by_file_location_with_the_public_names(
        tmp_path):
    shutil.copy(HOST_SRC, tmp_path / "checks_host.py")
    shutil.copy(RUNTIME_SRC, tmp_path / "checks_runtime.py")
    host = _load(tmp_path / "checks_host.py", "_copy_checks_host")
    runtime = host.runtime()
    assert runtime is not None
    for name in ("log_firing", "load_manifest", "armed_for", "body_path",
                 "check_timeout"):
        assert callable(getattr(runtime, name)), name
    assert RELAY in host.PROFILES


# ---- `daimon ruling checks` states what the relay is -----------------------


def _checks(project, capsys, *extra):
    from daimon_briefing import cli
    assert cli.main(["ruling", "checks", "--project", str(project),
                     *extra]) == 0
    return capsys.readouterr().out


def test_ruling_checks_lists_the_relay_at_each_intent(
        tmp_path, capsys):
    for intent in ("enforce", "warn", "record-only"):
        _arm(tmp_path, intent=intent, subject=f"rule {intent}")
    checks_sync.sync(str(tmp_path), writer=Writer.HUMAN)
    rows = json.loads(_checks(tmp_path, capsys, "--json"))["rows"]
    relay = [r for r in rows if r["host"] == RELAY]
    assert len(relay) == 3
    assert {r["mode"] for r in relay} == {"enforce", "warn", "record-only"}


def test_ruling_checks_says_the_relay_has_no_hook_script(tmp_path, capsys):
    _arm(tmp_path)
    checks_sync.sync(str(tmp_path), writer=Writer.HUMAN)
    payload = json.loads(_checks(tmp_path, capsys, "--json"))
    assert payload["no_hook_script"] == [RELAY]
    out = _checks(tmp_path, capsys)
    assert f"{RELAY} has no hook script to install" in out


def test_the_no_hook_script_line_is_absent_when_no_ruling_lists_hosts(
        tmp_path, capsys):
    assert "no hook script" not in _checks(tmp_path, capsys)
