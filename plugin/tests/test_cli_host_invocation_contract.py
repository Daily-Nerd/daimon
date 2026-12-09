"""The host's invocation pattern, pinned as a consumer contract (#1223).

A host (or a hook, or the host API's heal child) runs the CLI in a child with
no terminal, `cwd` and DAIMON_PROJECT_DIR both the project, and `--project`
naming it. That read is the own bucket and must be answered, whatever the
tenant or git posture, or a host breaks silently. Real subprocesses: the
decision is made from the child's own observed stdin and environment."""
import json
import os
import subprocess
import sys

import pytest

from daimon_briefing import config, refutations

CLI = [sys.executable, "-m", "daimon_briefing.cli"]


def _child(argv, project, tmp_path, *, tenant=False, sealed=False, stdin=None):
    env = dict(os.environ)
    for name in [k for k in env if k.startswith("DAIMON_")]:
        if name not in ("DAIMON_CHECKPOINT_DIR", "DAIMON_LOG_DIR",
                        "DAIMON_HOME"):
            del env[name]
    env["DAIMON_CHECKPOINT_DIR"] = str(config.checkpoint_dir())
    env["DAIMON_LOG_DIR"] = str(config.log_dir())
    env["DAIMON_PROJECT_DIR"] = str(project)
    env["HOME"] = str(tmp_path)
    if tenant:
        env["DAIMON_TENANT_SCOPED"] = "1"
    if sealed:
        env["DAIMON_GIT_POSTURE"] = "sealed"
    return subprocess.run(
        [*CLI, *argv], cwd=str(project), env=env, text=True,
        capture_output=True, timeout=120,
        stdin=subprocess.DEVNULL if stdin is None else None, input=stdin)


@pytest.fixture
def project(tmp_path, tmp_checkpoint_dir):
    root = tmp_path / "policy"
    root.mkdir()
    refutations.assert_ruling(
        subject="gate", verdict="gates fire", scope="rules",
        evidence=["issue:1"], channel="cli-tty", ratified=True,
        project_dir=str(root))
    return root


@pytest.mark.parametrize("tenant", [False, True], ids=["plain", "tenant"])
@pytest.mark.parametrize("sealed", [False, True], ids=["ambient", "sealed"])
def test_a_hosts_childs_ruling_list_answers_for_its_own_project(
        project, tmp_path, tenant, sealed):
    got = _child(["ruling", "list", "--json", "--state", "active",
                  "--project", str(project)], project, tmp_path,
                 tenant=tenant, sealed=sealed)
    assert got.returncode == 0, got.stderr
    assert [r["verdict"] for r in json.loads(got.stdout)] == ["gates fire"]


@pytest.mark.parametrize("tenant", [False, True], ids=["plain", "tenant"])
@pytest.mark.parametrize("sealed", [False, True], ids=["ambient", "sealed"])
def test_a_hosts_child_serialize_is_not_refused_for_its_own_project(
        project, tmp_path, tenant, sealed):
    transcript = tmp_path / "S-host.jsonl"
    transcript.write_text(json.dumps({
        "type": "user", "message": {"role": "user", "content": "hi"},
        "timestamp": "2026-07-01T10:00:00Z"}) + "\n", encoding="utf-8")
    got = _child(["serialize", str(transcript), "--project", str(project)],
                 project, tmp_path, tenant=tenant, sealed=sealed)
    text = got.stdout + got.stderr
    assert config.CLI_SCOPE_REFUSAL not in text
    assert config.TENANT_SCOPE_REFUSAL not in text
    assert "ScopeRefused" not in text
    # it got past the scope decision to the capture preflight (no LLM here)
    assert "no LLM API key" in text
