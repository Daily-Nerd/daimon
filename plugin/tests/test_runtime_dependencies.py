"""The package has no runtime dependency: stdlib only.

The only dependency was the TOML backport that read the team project file, and
that file is no longer read.

Read from the installed distribution's metadata, not by parsing pyproject.toml:
the stdlib TOML reader only exists from Python 3.11, and the kernel floor is
3.10, so a test that parses TOML would itself need the dependency it checks.
"""
import subprocess
import sys
from importlib import metadata


def test_the_package_has_no_runtime_dependency():
    requires = metadata.requires("daimon-briefing") or []
    runtime = [r for r in requires if "extra ==" not in r]
    assert runtime == []


def test_the_package_imports_without_tomli():
    code = ("import sys\nsys.modules['tomli'] = None\n"
            "import daimon_briefing.cli, daimon_briefing.recall, "
            "daimon_briefing.privacy, daimon_briefing.store\n"
            "assert sys.modules['tomli'] is None\n")
    done = subprocess.run([sys.executable, "-I", "-c", code],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
