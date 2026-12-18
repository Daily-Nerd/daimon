"""Host contract for q-b168586b4d4d. Run with pytest; no provider login needed."""
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest


pytestmark = pytest.mark.skipif(os.name != "posix", reason="uses POSIX inherited fds")
CANARY = "synthetic-fd-host-canary"
TRANSCRIPT = Path(__file__).parent / "fixtures" / "sample_transcript.md"


@pytest.fixture
def host(tmp_path, sample_checkpoint):
    # Start with an isolated environment so a developer's saved login, configuration
    # or real provider executable can never satisfy the test.
    env = {
        "HOME": str(tmp_path),
        "PATH": str(tmp_path),
        "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
        "DAIMON_PROJECT_DIR": str(tmp_path),
        "DAIMON_LLM_BACKEND": "claude-cli",
        "DAIMON_MIN_MESSAGES": "1",
    }
    stub = tmp_path / "claude"
    stub.write_text(f"#!{sys.executable}\n" + textwrap.dedent(f"""
        import json, os, sys
        from pathlib import Path
        if "--help" in sys.argv:
            print("--no-session-persistence")
            sys.exit(0)
        sys.stdin.read()
        token = {CANARY!r}
        used = [v for v in ("CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR",
                            "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR") if v in os.environ]
        assert len(used) == 1, used
        fd = int(os.environ[used[0]])
        with os.fdopen(fd, "rb") as stream:
            assert stream.read() == token.encode()
        assert all(token not in value for value in os.environ.values())
        assert all(token not in arg for arg in sys.argv)
        Path({str(tmp_path / "delivered")!r}).write_text(used[0])
        print({json.dumps({"result": json.dumps(sample_checkpoint)})!r})
    """), encoding="utf-8")
    stub.chmod(0o700)

    def run(args, credential, **extra_env):
        read_fd, write_fd = os.pipe()
        with os.fdopen(read_fd, "rb") as reader:
            with os.fdopen(write_fd, "wb") as writer:
                writer.write(credential)
            return subprocess.run(
                [sys.executable, "-m", "daimon_briefing.cli", *args],
                cwd=tmp_path, stdin=subprocess.DEVNULL, capture_output=True,
                text=True, timeout=30, pass_fds=(reader.fileno(),),
                env={**env, "DAIMON_CREDENTIAL_FD": str(reader.fileno()),
                     "DAIMON_CREDENTIAL_NAME": "CLAUDE_CODE_OAUTH_TOKEN", **extra_env})
    return run


def test_host_serializes_with_only_an_inherited_credential(host, tmp_path):
    check = host(["configure", "--check", "--json"], CANARY.encode())
    assert check.returncode == 0, check.stderr
    assert json.loads(check.stdout)["ready"] is True

    serialize = ["serialize", str(TRANSCRIPT.resolve()), "--host", "test-host"]
    result = host(serialize, CANARY.encode())
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "delivered").is_file()
    assert CANARY not in result.stdout + result.stderr

    # An unchanged transcript normally short-circuits with success. The host
    # still needs an explicit signal when it supplied a broken credential.
    repeated = host(serialize, b"")
    assert repeated.returncode != 0
    assert "credential-fd-unusable" in repeated.stdout + repeated.stderr


@pytest.mark.parametrize(("name", "variable"), [
    ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR"),
    ("ANTHROPIC_API_KEY", "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR"),
])
def test_the_credential_name_picks_the_descriptor_variable(host, tmp_path, name, variable):
    serialize = ["serialize", str(TRANSCRIPT.resolve()), "--host", "test-host"]
    result = host(serialize, CANARY.encode(), DAIMON_CREDENTIAL_NAME=name)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "delivered").read_text() == variable
    assert CANARY not in result.stdout + result.stderr


def test_a_name_the_preset_does_not_list_is_refused(host):
    check = host(["configure", "--check", "--json"], CANARY.encode(),
                 DAIMON_CREDENTIAL_NAME="OPENAI_API_KEY")
    assert check.returncode != 0
    assert json.loads(check.stdout)["reason"] == "credential-fd-unusable"


@pytest.mark.parametrize("credential", [(CANARY + "\n").encode(), b"  ", b"key\x01"],
                         ids=["multiline", "blank", "control"])
def test_invalid_credential_refuses_even_with_saved_key(host, tmp_path, credential):
    settings_dir = tmp_path / ".daimon"
    settings_dir.mkdir(exist_ok=True)
    (settings_dir / "env").write_text(
        "DAIMON_LLM_API_KEY=saved-placeholder\nDAIMON_LLM_MODEL=test\n",
        encoding="utf-8")
    check = host(["configure", "--check", "--json"], credential,
                 DAIMON_LLM_BACKEND="litellm", DAIMON_CREDENTIAL_NAME="DAIMON_LLM_API_KEY")
    assert check.returncode != 0
    assert json.loads(check.stdout)["reason"] == "credential-fd-unusable"
    assert CANARY not in check.stdout + check.stderr


@pytest.mark.parametrize(("data", "expected_rc", "message"), [
    (b"", 1, "credential-fd-unusable"),
    (CANARY.encode(), 0, "unchanged"),
], ids=["empty-descriptor", "usable-descriptor"])
def test_unchanged_transcript_checks_explicit_credential_first(
        sample_checkpoint, monkeypatch, capsys, data, expected_rc, message):
    from daimon_briefing import cli, config, credential_fd, store, transcript
    from daimon_briefing.surfaces import Writer

    session = TRANSCRIPT.stem
    checkpoint = {**sample_checkpoint, "session_id": session,
                  "transcript_hash": transcript.file_sha256(TRANSCRIPT)}
    store.write_checkpoint(session, checkpoint, writer=Writer.HUMAN)
    monkeypatch.setattr(credential_fd, "_credential", None)
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setenv("DAIMON_LLM_MODEL", "test")
    monkeypatch.setenv("DAIMON_CREDENTIAL_NAME", "DAIMON_LLM_API_KEY")
    read_fd, write_fd = os.pipe()
    with os.fdopen(write_fd, "wb") as writer:
        writer.write(data)
    os.set_inheritable(read_fd, True)
    monkeypatch.setenv("DAIMON_CREDENTIAL_FD", str(read_fd))

    assert cli.main(["serialize", str(TRANSCRIPT)]) == expected_rc
    captured = capsys.readouterr()
    assert message in captured.err + captured.out
    assert message in (config.log_dir() / "serialize.log").read_text()


@pytest.mark.parametrize("args", [["serialize", "unused"], ["serialize", "unused", "--host", "test"],
                                  ["heal"], ["configure", "--check"], ["status"]])
def test_credential_claim_precedes_cli_operation(tmp_path, monkeypatch, args):
    import errno
    from daimon_briefing import cli, credential_fd

    path = tmp_path / "host-token"
    path.write_bytes(CANARY.encode())
    fd = os.open(path, os.O_RDONLY)
    os.set_inheritable(fd, True)
    monkeypatch.setattr(credential_fd, "_credential", None)
    monkeypatch.setenv("DAIMON_CREDENTIAL_FD", str(fd))
    monkeypatch.setenv("DAIMON_CREDENTIAL_NAME", "DAIMON_LLM_API_KEY")

    class OperationEntered(Exception):
        pass

    def observe_entry():
        try:
            os.fstat(fd)
        except OSError as exc:
            assert exc.errno == errno.EBADF
        else:
            os.close(fd)
            pytest.fail("CLI operation began with the host credential descriptor open")
        raise OperationEntered

    monkeypatch.setattr(cli.identity, "operation", observe_entry)
    with pytest.raises(OperationEntered):
        cli.main(args)


def test_unrelated_cli_command_does_not_read_host_credential(tmp_path):
    path = tmp_path / "host-token"
    path.write_bytes(CANARY.encode())
    with path.open("rb") as reader:
        result = subprocess.run(
            [sys.executable, "-m", "daimon_briefing.cli", "request", "list", "--json"],
            cwd=tmp_path, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, timeout=30, pass_fds=(reader.fileno(),),
            env={"HOME": str(tmp_path), "PATH": str(tmp_path),
                 "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
                 "DAIMON_PROJECT_DIR": str(tmp_path),
                 "DAIMON_CREDENTIAL_FD": str(reader.fileno()),
                 "DAIMON_CREDENTIAL_NAME": "DAIMON_LLM_API_KEY"})
        assert result.returncode == 0, result.stderr
        assert reader.tell() == 0
