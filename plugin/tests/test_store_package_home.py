"""The checkpoint store lives in `daimon_briefing.store` (#1587 stage 4a).

`store/__init__.py` is the old `store.py`, moved with git mv and not split.
`from daimon_briefing import store` and every `store.X` name, private ones
that tests and sibling repos patch included, still resolve to a definition in
that file, so a patch keeps landing where the name is defined.
"""

import importlib
from pathlib import Path

from daimon_briefing import store


def test_store_is_a_package_whose_init_is_the_old_module():
    mod = importlib.import_module("daimon_briefing.store")
    assert mod is store
    assert Path(mod.__file__).as_posix().endswith("daimon_briefing/store/__init__.py")
    assert mod.__name__ == "daimon_briefing.store"


def test_the_old_flat_file_is_gone():
    pkg = Path(store.__file__).parent.parent
    assert not (pkg / "store.py").exists()


def test_the_pinned_names_stay_defined_in_the_package_init():
    for name in ("project_bucket", "project_slug", "bucket_of", "read_meta",
                 "write_checkpoint", "append_event", "_created_epoch"):
        obj = getattr(store, name)
        assert obj.__module__ == "daimon_briefing.store", name
