"""`daimon serve` is a stub: the local viewer was removed and the host that
runs daimon provides the interface. The verb keeps accepting its old flags so
an old invocation gets the explanation instead of an argparse error, and it
exits 2."""
import importlib.util

import pytest

from daimon_briefing import cli

_OLD_FLAGS = ["--data-dir", "x", "--project-dir", "y", "--port", "7800",
              "--no-browser"]


@pytest.mark.parametrize("argv", [["serve"], ["serve", *_OLD_FLAGS]])
def test_serve_says_the_viewer_was_removed_and_exits_2(argv, capsys, tmp_path,
                                                       monkeypatch):
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path))
    assert cli.main(argv) == 2
    out = capsys.readouterr()
    text = (out.out + out.err).strip()
    assert len(text.splitlines()) == 1
    assert "removed" in text and "host that runs daimon" in text


def test_the_viewer_package_is_gone():
    assert importlib.util.find_spec("daimon_ui") is None
