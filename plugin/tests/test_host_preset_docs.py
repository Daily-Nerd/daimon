"""The host-mode contract is documented where a host reads it, in both
languages, and the documented sets are pinned to their source: a new refusal
reason or a new setting fails here until the pages say so."""
from pathlib import Path

import pytest

from daimon_briefing import api, config

_SITE = Path(__file__).parents[2] / "website"
_ES = _SITE / "i18n/es/docusaurus-plugin-content-docs/current"
PYTHON_API = [_SITE / "docs/reference/python-api.md", _ES / "reference/python-api.md"]
CONFIGURATION = [_SITE / "docs/reference/configuration.md", _ES / "reference/configuration.md"]
_EN_HOSTS = _SITE / "docs" / "hosts"
HOST_PAGES = [_EN_HOSTS / "codex.md", _ES / "hosts" / "codex.md",
              _EN_HOSTS / "claude-code.md", _ES / "hosts" / "claude-code.md"]
HOST_NAMES = ("DAIMON_LLM_HOST", "DAIMON_LLM_HOST_PROGRAM", "DAIMON_LLM_HOST_MODEL",
              "DAIMON_LLM_HOST_CONFIG_HOME", "DAIMON_LLM_HOST_CONFIG_SHA256",
              "DAIMON_LLM_HOST_PROGRAM_SHA256")


@pytest.mark.parametrize("page", PYTHON_API, ids=lambda p: p.parts[-4] if "i18n" in p.parts else "en")
def test_every_refusal_reason_and_the_cause_are_documented(page):
    text = page.read_text(encoding="utf-8")
    for reason in api.HOST_PRESET_REASONS:
        assert f"`{reason}`" in text, reason
    for name in ("api.host_preset()", "HostPresetRefused", "host-preset", "HostPreset"):
        assert name in text, name


@pytest.mark.parametrize("page", CONFIGURATION, ids=lambda p: "es" if "i18n" in p.parts else "en")
def test_every_host_setting_has_a_row(page):
    text = page.read_text(encoding="utf-8")
    for name in HOST_NAMES:
        assert f"| `{name}` |" in text, name


def test_the_documented_host_settings_are_the_ones_config_reads():
    source = Path(config.__file__).read_text(encoding="utf-8")
    for name in HOST_NAMES[1:]:
        assert f'"{name}"' in source, name


@pytest.mark.parametrize("page", HOST_PAGES, ids=lambda p: f"{p.name}-{'es' if 'i18n' in p.parts else 'en'}")
def test_the_host_pages_describe_host_mode(page):
    text = page.read_text(encoding="utf-8")
    assert "DAIMON_LLM_HOST" in text and "host-preset" in text


def test_the_codex_page_lists_the_plan_and_what_stays_with_the_host():
    en = HOST_PAGES[0].read_text(encoding="utf-8")
    for word in ("--strict-config", "-m", "DAIMON_LLM_HOST_CONFIG_SHA256", "config-home",
                 "backend-not-preset"):
        assert word in en, word
    assert "No model is pinned unless a host declares one" in en
