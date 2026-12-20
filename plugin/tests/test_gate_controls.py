"""#944, rescoped: a gate constant must be proven able to BOTH fire and stay silent.

The original shape was a registry of deterministic gate METRICS. The inventory
killed it: daimon has exactly two such metrics and both already carry
disagreeing controls, so the registry would have refused nothing and reported
a clean sweep, which is the defect it existed to prevent.

The population that actually failed is different. Of six one-directional-health
failures on 2026-09-05, the one living in this repo was a test that asserted no
residue using the same enumeration the code under test walks, so it could not
fail for a missing case no matter how many were missing (#620, fixed in #945).

So the rule is aimed at the tests, not at a runtime registry: every threshold
that gates a rendered warning must be named here, with a control that produces
a DIFFERENT outcome on each side of it. A control that only ever shows the
firing case passes against a gate wired to fire always; one that only ever
shows silence passes against a gate wired to fire never. Only the pair
separates a live gate from either dead one.

The discovery half is what gives this teeth: the constants are found by
scanning the source, so adding a new `_*_GATE_*` without a control fails here
rather than shipping unproven.
"""
import re
from functools import partial
from pathlib import Path

import pytest

from daimon_briefing import cli, ledger, worldcheck
from daimon_briefing.render import stats as render_stats

_SRC = Path(__file__).parent.parent / "daimon_briefing"

# A threshold whose whole job is to gate a rendered warning. Deliberately
# narrow: `GATE` in the name is the declaration that something is judged
# against it. Widening this pattern widens the obligation below, which is the
# intended direction if more gates appear.
_GATE_CONST_RE = re.compile(r"^(_[A-Z0-9_]*GATE[A-Z0-9_]*)\s*=", re.M)


def _declared_gate_constants() -> set[str]:
    # rglob, not glob: the flat scan stopped at the package root, so
    # `_AGE_GATE_DAYS` in cli/__init__.py was never under the obligation at
    # all. It happened to carry a disagreeing pair already (test_cli.py), so
    # the hole cost nothing this time, which is exactly how a discovery scan
    # that reports coverage it does not have stays invisible.
    found: set[str] = set()
    for path in sorted(_SRC.rglob("*.py")):
        found |= set(_GATE_CONST_RE.findall(path.read_text(encoding="utf-8")))
    return found


def _window(**over) -> dict:
    base = {"days": 14, "success": 10, "skipped": 0, "errors": 0,
            "fallback_attempts": 0, "fallback_serializes": 0, "starved": 0,
            "error_rate_pct": 0.0}
    base.update(over)
    return base


def _fired(marker: str, w: dict) -> bool:
    # NOTE: the renderer takes the STATS dict and reads ["window"] out of it,
    # returning [] for anything without that key. Passing the bare window here
    # made every "must stay silent" case pass for the wrong reason: no lines
    # because the shape was wrong, not because the gate held. The disagreement
    # assertion below is what surfaced it. Keep the wrapper.
    return any(marker in ln
               for ln in render_stats._capture_window_lines({"window": w}))


# A stats gate is proven through the renderer; the marker is bound here so the
# probe below has one shape for every gate.
def _renders(marker: str):
    return partial(_fired, marker)


# #452's gate is not a stats gate: it decides one recall row at a time and
# renders no line, so it is proven through the predicate itself. `age_days` is
# passed explicitly and `term_hits` is held weak on BOTH sides, so the pair
# pivots on _AGE_GATE_DAYS alone and not on _STALE_MIN_HITS beside it.
_GATE_NOW = 1_800_000_000.0


def _age_gate_blocks(age_days: float) -> bool:
    return cli.age_gate_blocks({"term_hits": 1}, _GATE_NOW, age_days=age_days)


# Worldcheck's claim gates decide whether a note makes a claim at all, so they
# are proven through the predicate on the text BEFORE a target. `_NEGATED_RE`
# carries "GATE" only inside "NEGATED", but it is a real gate and the scan
# found it; `_PLANNED_RE` is the same kind of gate and is named here on
# purpose, although its name escapes the scan.
def _negated_before_target(before: str) -> bool:
    return worldcheck._negated(before, len(before))


def _planned_before_target(before: str) -> bool:
    return worldcheck._planned(before, len(before))


# metric name -> (probe, input that MUST fire it, input that MUST leave it silent)
CONTROLS: dict = {
    "_CAPTURE_ERROR_GATE_PCT": (
        _renders("capture error rate"),
        _window(errors=5, success=5, error_rate_pct=50.0),
        _window(errors=0, success=10, error_rate_pct=0.0),
    ),
    "_RESCUE_GATE_PCT": (
        _renders("rescue succeeded"),
        _window(fallback_attempts=3, fallback_serializes=1),
        _window(fallback_attempts=2, fallback_serializes=1),
    ),
    "_AGE_GATE_DAYS": (
        _age_gate_blocks,
        30.0,
        1.0,
    ),
    "_NEGATED_RE": (
        _negated_before_target,
        "never created ",
        "created ",
    ),
    "_PLANNED_RE": (
        _planned_before_target,
        "then the remote branch ",
        "the remote branch ",
    ),
}


def test_every_gate_constant_is_named_by_a_control():
    """The teeth. A new `_*_GATE_*` constant fails here until someone proves
    it can both fire and stay silent, rather than shipping unproven."""
    missing = _declared_gate_constants() - set(CONTROLS)
    assert not missing, (
        f"gate constant(s) with no disagreeing control: {sorted(missing)}. "
        "Add an entry to CONTROLS showing one input that fires it and one "
        "that does not.")


def test_the_scan_finds_the_constants_we_know_exist():
    """Negative control on the DISCOVERY half. If the regex silently stopped
    matching, the obligation above would pass by finding nothing, which is
    the failure mode this whole file is about."""
    found = _declared_gate_constants()
    assert "_CAPTURE_ERROR_GATE_PCT" in found
    assert "_RESCUE_GATE_PCT" in found
    # Lives in cli/__init__.py: the scan must walk subpackages, or a whole
    # directory of thresholds sits outside the obligation while this file
    # still reads as coverage.
    assert "_AGE_GATE_DAYS" in found, "the scan must reach subpackages"
    assert "_DECAY_FLOOR" not in found, "the pattern must stay narrow"


@pytest.mark.parametrize("name", sorted(CONTROLS))
def test_each_gate_actually_fires_on_its_firing_case(name):
    probe, firing, _ = CONTROLS[name]
    assert probe(firing), f"{name} never fires; a gate wired off"


@pytest.mark.parametrize("name", sorted(CONTROLS))
def test_each_gate_actually_stays_silent_on_its_silent_case(name):
    probe, _, silent = CONTROLS[name]
    assert not probe(silent), f"{name} always fires; a gate wired on"


# The stats gates only, each with a window that leaves it EVALUATED and
# silent, plus the noun its margin line uses for the threshold. Mapped to the
# ledger constant so the wording is checked against the number the gate is
# actually judged against.
STATS_GATE_MARGINS: dict = {
    "_CAPTURE_ERROR_GATE_PCT": (
        "gate", _window(errors=0, success=10, error_rate_pct=0.0)),
    "_RESCUE_GATE_PCT": (
        "floor", _window(fallback_attempts=2, fallback_serializes=2)),
}


def test_every_margin_entry_is_a_registered_gate():
    """A margin for something that carries no disagreeing control would report
    fragility about a gate nobody has proven is alive."""
    assert set(STATS_GATE_MARGINS) <= set(CONTROLS)


@pytest.mark.parametrize("name", sorted(STATS_GATE_MARGINS))
def test_each_margin_line_names_the_constant_it_is_judged_against(
        name, monkeypatch):
    """#944's companion convention, with the same teeth as the rest of the
    file. A threshold typed into the wording as a literal reads correct today
    and lies the day the constant moves, so the line is proven to FOLLOW the
    constant: same window, different constant, different number."""
    noun, silent = STATS_GATE_MARGINS[name]
    lines = render_stats._capture_window_lines({"window": silent})
    assert any(f"against the {getattr(ledger, name)}% {noun}" in ln
               for ln in lines), f"{name}'s margin line does not name it"
    monkeypatch.setattr(ledger, name, getattr(ledger, name) + 7)
    moved = render_stats._capture_window_lines({"window": silent})
    assert any(f"against the {getattr(ledger, name)}% {noun}" in ln
               for ln in moved), \
        f"{name}'s margin line carries a typed literal, not the constant"


@pytest.mark.parametrize("name", sorted(CONTROLS))
def test_the_two_cases_disagree(name):
    """States the point directly: a control whose two sides agree proves
    nothing, however many cases it lists."""
    probe, firing, silent = CONTROLS[name]
    assert probe(firing) != probe(silent), \
        f"{name}'s control does not disagree with itself"
