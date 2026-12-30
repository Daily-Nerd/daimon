"""api.host_preset: the plan a host reads before it starts the serialize
child is the plan the child runs (fixtures and fake programs come from
test_host_preset)."""
import pytest

from daimon_briefing import api
from daimon_briefing.serialize import llm
from tests import test_host_preset as base

LLM_VARS, MSG = base.LLM_VARS, base.MSG
host = base.host  # the same parametrized fixture: codex and claude


def test_api_host_preset_is_the_plan_the_child_runs(host):
    plan = api.host_preset()
    assert isinstance(plan, api.HostPreset)
    llm.chat(MSG)
    ran = [w for w in host.ran[0][0] if w not in ("--ephemeral", "--no-session-persistence",
                                                   "--tools=", "--setting-sources=")]
    assert ran == list(plan.argv)
    assert plan.program == str(host.program)
    assert plan.config_home == (str(host.home) if host.preset is llm.CODEX_CLI else None)


def test_api_host_preset_is_none_without_the_declaration(tmp_path, monkeypatch):
    for var in LLM_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DAIMON_ENV_FILE", str(tmp_path / "env"))
    assert api.host_preset() is None


def test_api_host_preset_refuses_with_a_closed_reason_and_checks_the_program_hash(host):
    host.set(DAIMON_LLM_HOST_PROGRAM_SHA256="0" * 64)
    with pytest.raises(api.HostPresetRefused) as err:
        api.host_preset()
    assert err.value.reason == "program-hash-mismatch" and err.value.reason in api.HOST_PRESET_REASONS


def test_the_credential_home_is_read_from_the_same_row(host):
    assert api.host_preset().credential == host.preset.host_spec.credential
    assert {p.name: p.host_spec.credential for p in llm.PRESETS} == {
        "claude-cli": "descriptor", "codex-cli": "config-home"}
