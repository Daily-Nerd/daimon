"""The package has no runtime dependency: stdlib only.

The only dependency was the TOML backport that read the team project file, and
that file is no longer read.
"""
import subprocess
import sys
import tomllib
from pathlib import Path


def test_the_package_has_no_runtime_dependency():
    root = Path(__file__).resolve().parents[1]
    meta = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))
    assert meta["project"].get("dependencies", []) == []


def test_the_package_imports_without_tomli():
    code = ("import sys\nsys.modules['tomli'] = None\n"
            "import daimon_briefing.cli, daimon_briefing.recall, "
            "daimon_briefing.privacy, daimon_briefing.store\n"
            "assert sys.modules['tomli'] is None\n")
    done = subprocess.run([sys.executable, "-I", "-c", code],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
