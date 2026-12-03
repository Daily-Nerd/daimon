"""#1470: Ctrl-C is a cancellation, not a crash.

`_crash_stamp_excepthook` is installed for every verb. It used to stamp every
uncaught exception, KeyboardInterrupt included, so a person who pressed Ctrl-C
at a prompt got a `--- crash ... ---` header (the line `status` counts) and a
traceback. The hook now leaves KeyboardInterrupt out and prints one short line.

Exit status: the hook returns and does not exit on its own. CPython, after an
unhandled KeyboardInterrupt, re-delivers SIGINT with the default handler once
the hook has run, so the shell sees a death by SIGINT (130), the same as a
plain Python script. Pinned below against the real signal path.
"""
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from daimon_briefing import cli

SECRET = "AKIAABCDEFGHIJKLMNOP"  # redact.py's aws-key shape, synthetic


def _exc_info(exc: BaseException):
    try:
        raise exc
    except BaseException:  # noqa: BLE001 - capturing KeyboardInterrupt on purpose
        return sys.exc_info()


def test_keyboard_interrupt_prints_one_line_and_no_crash_block(capsys):
    cli._crash_stamp_excepthook(*_exc_info(KeyboardInterrupt()))
    err = capsys.readouterr().err
    assert "--- crash" not in err
    assert "Traceback" not in err
    assert err.strip() == "interrupted"


def test_a_real_uncaught_exception_is_still_stamped_and_redacted(capsys):
    cli._crash_stamp_excepthook(*_exc_info(RuntimeError(f"using {SECRET} failed")))
    err = capsys.readouterr().err
    assert err.startswith("--- crash ")
    assert "Traceback" in err
    assert SECRET not in err


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signal delivery")
def test_sigint_while_a_verb_waits_is_not_reported_as_a_crash(tmp_path):
    env = {
        **os.environ,
        "HOME": str(tmp_path / "home"),
        "DAIMON_CHECKPOINT_DIR": str(tmp_path / "ckpt"),
        "DAIMON_LOG_DIR": str(tmp_path / "log"),
    }
    Path(env["HOME"]).mkdir()
    proc = subprocess.Popen(
        [sys.executable, "-m", "daimon_briefing.cli", "transport", "ingest",
         "--envelope-id", "e1", "--org", "o", "--sender-kid", "k",
         "--recipient-kid", "k", "--recipient-person", "p",
         "--content-type", "daimon.request/1"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env=env, cwd=tmp_path,
        # A backgrounded child may inherit SIGINT ignored; a terminal Ctrl-C
        # reaches a foreground one with the default handler.
        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
    )
    try:
        time.sleep(1.5)  # let it import and block on stdin
        proc.send_signal(signal.SIGINT)
        _, err = proc.communicate(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    text = err.decode("utf-8", "replace")
    assert "--- crash" not in text, text
    assert "Traceback" not in text, text
    assert re.search(r"\binterrupted\b", text), text
    assert proc.returncode in (-signal.SIGINT, 130), proc.returncode
