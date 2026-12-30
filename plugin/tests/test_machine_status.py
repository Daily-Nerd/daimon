"""#1414: the machine status read.

Every run here is a shell script standing in for `handsal-check` at the
replaced path constant, with the platform constant replaced. Nothing here runs
an installed checker (the autouse fixture in conftest.py)."""

import ast
import hashlib
import io
import json
import os
import re
import shlex
import time
from pathlib import Path

import pytest

from daimon_briefing import (authority, cli, config, machine_status, multihash,
                             render, testing)
from daimon_briefing.cli import status as status_cmd
from daimon_briefing.multihash import wrap
from daimon_briefing.mcp import server as mcp_server

pytestmark = pytest.mark.skipif(
    os.name == "nt", reason="by design: the fake checker is a POSIX script and "
    "the checker is only ever read on macOS")



def _org(name):
    """An organization id in the form handsal writes: a hash string."""
    return wrap(hashlib.sha256(str(name).encode()).digest())


ORG_A, ORG_B, ORG_C = _org("a"), _org("b"), _org("c")


def _short(org):
    """handsal's `hash12`: the 12 characters after `uEi`, in groups of four."""
    return f"{org[3:7]} {org[7:11]} {org[11:15]}"

KID = "k-device"


def _keys(*orgs, **extra):
    return json.dumps({"keys": [{"device_kid": KID, "org": o} for o in orgs],
                       "reason": "ok", **extra})


def _enrolled(flag, reason):
    return json.dumps({"enrolled": flag, "reason": reason})


def _say(text):
    return f"printf '%s\\n' {shlex.quote(text)}"


class Fake:
    """A checker whose behaviour per command and org is a shell snippet."""

    def __init__(self, directory: Path):
        self.dir = directory
        self.path = directory / "handsal-check"
        self.log = directory / "calls"

    def install(self, local_keys, orgs=None):
        cases = "".join(f"  *{org}*) {body} ;;\n"
                        for org, body in (orgs or {}).items())
        self.path.write_text(
            "#!/bin/sh\n"
            "input=$(/bin/cat)\n"
            f"printf '%s %s\\n' \"$1\" \"$input\" >> {shlex.quote(str(self.log))}\n"
            "case \"$1\" in\n"
            f"local-keys) {local_keys} ;;\n"
            "enrolled) case \"$input\" in\n" + cases +
            "  esac ;;\n"
            "esac\n", encoding="utf-8")
        self.path.chmod(0o755)

    def answer(self, *orgs, **per_org):
        """`local-keys` lists `orgs`; each is enrolled unless `per_org` (keyed
        by a, b, c) says otherwise."""
        named = {"a": ORG_A, "b": ORG_B, "c": ORG_C}
        bodies = {o: _say(_enrolled(True, "ok")) for o in orgs}
        bodies.update({named[k]: v for k, v in per_org.items()})
        self.install(_say(_keys(*orgs)), bodies)

    def calls(self):
        return (self.log.read_text(encoding="utf-8").splitlines()
                if self.log.exists() else [])


@pytest.fixture
def fake(tmp_path, monkeypatch):
    d = tmp_path / "handsal-fake"
    d.mkdir()
    checker = Fake(d)
    monkeypatch.setattr(machine_status, "CHECKER_PATH", str(checker.path))
    monkeypatch.setattr(machine_status, "PLATFORM", "darwin")
    monkeypatch.setattr(machine_status, "DEADLINE_S", 60.0)
    return checker


@pytest.fixture(autouse=True)
def _own_project(tmp_path, monkeypatch):
    """`status` answers for the process's own project only, without a
    terminal."""
    (tmp_path / "proj").mkdir()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", str(tmp_path / "proj"))


def _rows():
    return [tuple(r) for r in machine_status.read()]


def _project(tmp_path):
    return str(tmp_path / "proj")


def _json_status(tmp_path, capsys):
    rc = cli.main(["status", "--project", _project(tmp_path), "--json"])
    return rc, json.loads(capsys.readouterr().out)


def _mcp_status(tmp_path):
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "daimon_status",
                       "arguments": {"project": _project(tmp_path)}}}
    out = io.StringIO()
    mcp_server.serve(io.StringIO(json.dumps(call) + "\n"), out)
    return json.loads(json.loads(out.getvalue())["result"]["content"][0]["text"])


def _alive(pid: int) -> bool:
    for _ in range(200):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        time.sleep(0.02)
    return True


# ---- C1: one value for every host --------------------------------------------

def test_cli_json_and_the_mcp_tool_carry_the_same_machine_field(
        fake, tmp_path, capsys):
    fake.answer(ORG_A, ORG_B, b=_say(_enrolled(False, "stale_view")))
    _rc, cli_payload = _json_status(tmp_path, capsys)
    mcp_payload = _mcp_status(tmp_path)
    assert cli_payload["machine"] == mcp_payload["machine"] == [
        {"org": ORG_A, "status": "enrolled", "reason": "ok"},
        {"org": ORG_B, "status": "stale", "reason": "stale_view"}]
    assert list(cli_payload)[-1] == "machine"


def test_an_organization_id_handsal_wrote_is_read(fake, monkeypatch,
                                                  tmp_path, capsys):
    text = (Path(__file__).parent / "handsal_contract_data"
            / "acts.json").read_text(encoding="utf-8")
    (org,) = set(re.findall(r'"org": "([^"]+)"', text))
    assert multihash.is_hashstr(org)
    fake.answer(org)
    assert _rows() == [(org, "enrolled", "ok")]
    monkeypatch.setattr(render, "supports_rich", lambda: False)
    cli.main(["status", "--project", _project(tmp_path)])
    assert (f"handsal: org {org[3:7]} {org[7:11]} {org[11:15]} enrolled"
            in capsys.readouterr().out)


# ---- C2, C8: the statuses ----------------------------------------------------

@pytest.mark.parametrize("flag,reason,status", [
    (False, "stale_view", "stale"),
    (False, "local_key_unknown", "not_set_up"),
    (False, "local_key_not_active", "broken"),
    (False, "fork", "broken"),
    (True, "fork", "broken"),
])
def test_an_org_reads_its_enrolled_answer(fake, flag, reason, status):
    fake.answer(ORG_A, a=_say(_enrolled(flag, reason)))
    assert _rows() == [(ORG_A, status, reason)]


def test_no_checker_shows_binary_missing_in_json_and_mcp(tmp_path, capsys,
                                                         monkeypatch):
    monkeypatch.setattr(machine_status, "PLATFORM", "darwin")
    want = [{"org": None, "status": "not_set_up", "reason": "binary_missing"}]
    _rc, payload = _json_status(tmp_path, capsys)
    assert payload["machine"] == want == _mcp_status(tmp_path)["machine"]


# ---- C4: no handsal, no process ----------------------------------------------

@pytest.fixture
def spawns(monkeypatch):
    seen = []
    real = machine_status.subprocess.Popen

    def spy(argv, *a, **kw):
        # `subprocess` is one module: the rest of status spawns git through it
        if str(argv[0]).endswith("handsal-check"):
            seen.append(argv)
        return real(argv, *a, **kw)
    monkeypatch.setattr(machine_status.subprocess, "Popen", spy)
    return seen


def test_a_machine_without_handsal_starts_no_process_and_no_thread(
        spawns, monkeypatch):
    monkeypatch.setattr(machine_status, "PLATFORM", "darwin")
    pending = machine_status.start()
    assert pending.thread is None
    assert [tuple(r) for r in pending.join()] == [
        (None, "not_set_up", "binary_missing")]
    assert spawns == []


def test_another_platform_reads_nothing(fake, spawns, monkeypatch):
    fake.answer(ORG_A)
    monkeypatch.setattr(machine_status, "PLATFORM", "linux")
    assert _rows() == [(None, "not_set_up", "unsupported_platform")]
    assert spawns == [] and fake.calls() == []


# ---- C7: a tenant scoped home ------------------------------------------------

def test_a_tenant_scoped_home_shows_no_org_and_runs_nothing(
        fake, spawns, tmp_path, capsys, monkeypatch):
    fake.answer(ORG_A)
    monkeypatch.setenv("DAIMON_TENANT_SCOPED", "1")
    want = [{"org": None, "status": "withheld", "reason": "tenant_scope"}]
    cli.main(["status", "--project", _project(tmp_path), "--json"])
    out = capsys.readouterr().out
    assert json.loads(out)["machine"] == want
    mcp = _mcp_status(tmp_path)
    assert mcp["machine"] == want
    cli.main(["status", "--project", _project(tmp_path)])
    human = capsys.readouterr().out
    for text in (out, json.dumps(mcp), human):
        assert ORG_A not in text and _short(ORG_A) not in text
    assert spawns == [] and fake.calls() == []


def test_the_tenant_flag_is_read_in_the_callers_context(fake, spawns):
    """A settings override does not follow a new thread, so the gate is
    decided before one starts."""
    fake.answer(ORG_A)
    with config.settings_override({"DAIMON_TENANT_SCOPED": "1"}):
        assert _rows() == [(None, "withheld", "tenant_scope")]
    assert spawns == []


# ---- a sandbox ----------------------------------------------------------------

@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_a_sandbox_never_runs_the_checker_and_reads_the_same_everywhere(
        fake, spawns, tmp_path, monkeypatch, platform):
    fake.answer(ORG_A)
    monkeypatch.setattr(machine_status, "PLATFORM", platform)
    with testing.sandbox(tmp_path / "sb"):
        assert _rows() == [(None, "not_set_up", "binary_missing")]
    assert spawns == [] and fake.calls() == []
    monkeypatch.setattr(machine_status, "PLATFORM", "darwin")
    assert _rows() == [(ORG_A, "enrolled", "ok")]


def test_status_inside_a_sandbox_shows_no_org(fake, tmp_path, capsys):
    fake.answer(ORG_A)
    root = tmp_path / "sb"
    with testing.sandbox(root, settings={
            "DAIMON_PROJECT_DIR": _project(tmp_path)}):
        _rc, payload = _json_status(tmp_path, capsys)
        assert payload["machine"] == _mcp_status(tmp_path)["machine"] == [
            {"org": None, "status": "not_set_up", "reason": "binary_missing"}]
    assert fake.calls() == []


def test_a_tenant_scoped_sandbox_still_reads_withheld(fake, tmp_path):
    fake.answer(ORG_A)
    with testing.sandbox(tmp_path / "sb",
                         settings={"DAIMON_TENANT_SCOPED": "1"}):
        assert _rows() == [(None, "withheld", "tenant_scope")]
    assert fake.calls() == []


# ---- what the checker is given -------------------------------------------------

def test_the_checker_gets_a_command_its_json_input_and_no_environment(
        fake, spawns, tmp_path, monkeypatch):
    monkeypatch.setenv("DAIMON_SECRET_MARKER", "leaked")
    env_file = tmp_path / "env-seen"
    fake.install(
        f"/usr/bin/env > {shlex.quote(str(env_file))}; {_say(_keys(ORG_A))}",
        {ORG_A: _say(_enrolled(True, "ok"))})
    assert _rows() == [(ORG_A, "enrolled", "ok")]
    assert [a[1:] for a in spawns] == [["local-keys"], ["enrolled"]]
    assert all(a[0] == str(fake.path) for a in spawns)
    local, enrolled = fake.calls()
    assert local == "local-keys {}"
    assert json.loads(enrolled.partition(" ")[2]) == {"device_kid": KID,
                                                      "org": ORG_A}
    assert "leaked" not in env_file.read_text()
    assert "HOME=" not in env_file.read_text()


def test_a_fake_checker_on_path_is_never_run(fake, tmp_path, monkeypatch):
    marker = tmp_path / "ran"
    on_path = tmp_path / "bin"
    on_path.mkdir()
    planted = on_path / "handsal-check"
    planted.write_text(f"#!/bin/sh\n: > {shlex.quote(str(marker))}\n")
    planted.chmod(0o755)
    monkeypatch.setenv("PATH", f"{on_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(machine_status, "CHECKER_PATH",
                        str(tmp_path / "absent"))
    assert _rows() == [(None, "not_set_up", "binary_missing")]
    assert not marker.exists()


# ---- local-keys: refusals and shape --------------------------------------------

@pytest.mark.parametrize("answer,status,reason", [
    ({"keys": None, "reason": "key_unavailable"}, "not_set_up",
     "key_unavailable"),
    ({"keys": None, "reason": "pin_missing"}, "not_set_up", "pin_missing"),
    ({"keys": None, "reason": "pin_malformed"}, "broken", "pin_malformed"),
    ({"keys": None, "reason": "signer_unavailable"}, "broken",
     "signer_unavailable"),
    ({"error": "unsupported_command"}, "broken", "unsupported_command"),
    ({"keys": None, "reason": "a_newer_code"}, "broken", "a_newer_code"),
    ({"keys": None}, "broken", "no_reason"),
    ({"error": 7}, "broken", "no_reason"),
    ({"error": "ok"}, "broken", "ok"),
])
def test_a_refusal_shows_its_own_code(fake, answer, status, reason):
    fake.install(_say(json.dumps(answer)))
    assert _rows() == [(None, status, reason)]
    assert len(fake.calls()) == 1


@pytest.mark.parametrize("answer", [
    '{"keys":[],"reason":"ok"}',
    '{"keys":null,"reason":"ok"}',
    '{"keys":{},"reason":"ok"}',
    '{"reason":"ok"}',
    _keys(ORG_A, extra=1),
    _keys(ORG_A, ORG_A),
    _keys(ORG_A + "\n"),
    _keys("\x1b[31m" + ORG_A[5:]),
    _keys("a" * 64),
    _keys(ORG_A[:-1]),
    '{"keys":["x"],"reason":"ok"}',
    '{"keys":[{"org":"' + ORG_A + '"}],"reason":"ok"}',
    '{"keys":[{"org":"' + ORG_A + '","device_kid":7}],"reason":"ok"}',
    '{"keys":[{"org":7,"device_kid":"k"}],"reason":"ok"}',
    '{"keys":[{"org":"' + ORG_A + '","device_kid":""}],"reason":"ok"}',
    '{"keys":[{"org":"' + ORG_A + '","device_kid":"' + "k" * 129
    + '"}],"reason":"ok"}',
], ids=["empty", "null", "object", "no keys", "extra key", "duplicate org",
        "trailing newline", "escape", "hex org", "short org", "not an object",
        "no kid", "kid not text", "org not text", "empty kid", "long kid"])
def test_an_ok_answer_of_the_wrong_shape_is_malformed(fake, answer):
    fake.install(_say(answer))
    assert _rows() == [(None, "broken", "malformed_answer")]
    assert len(fake.calls()) == 1


@pytest.mark.parametrize("answer", [
    {"keys": None, "reason": "bad\x1b[31m"},
    {"keys": None, "reason": "a" * 65},
    {"keys": None, "reason": "Pin Missing"},
    {"error": "x\ny"},
])
def test_a_reason_that_is_not_a_code_is_never_echoed(fake, tmp_path, capsys,
                                                     answer):
    fake.install(_say(json.dumps(answer)))
    _rc, payload = _json_status(tmp_path, capsys)
    assert payload["machine"] == [
        {"org": None, "status": "broken", "reason": "unreadable_reason"}]


def test_an_org_answer_with_an_unreadable_reason_is_not_echoed(fake):
    fake.answer(ORG_A, a=_say(_enrolled(False, "\x07bad")))
    assert _rows() == [(ORG_A, "broken", "unreadable_reason")]


def test_every_pinned_code_reads_the_local_keys_mapping(fake, monkeypatch):
    fake.answer(ORG_A)  # a file at the path; `_run` is replaced below
    table = json.loads(authority.reason_classes_bytes())
    for code in table["default"]:
        monkeypatch.setattr(machine_status, "_run",
                            lambda *a, _code=code: {"error": _code})
        (row,) = machine_status.read()
        want = authority.status_of(code, "local-keys")
        if want is authority.MachineStatus.ENROLLED:
            want = authority.MachineStatus.BROKEN
        assert (row.status, row.reason) == (want.value, code)


# ---- C3: a run that fails ----------------------------------------------------

@pytest.mark.parametrize("body,reason", [
    ("exit 3", "nonzero_exit"),
    ("exit 0", "unparseable_output"),
    (_say("not json"), "unparseable_output"),
    (_say("{}") + "; " + _say("{}"), "unparseable_output"),
    (_say("[" * 30000), "unparseable_output"),
    ("printf '\\377\\n'", "unparseable_output"),
    (_say("[1]"), "not_an_object"),
    (_say('"ok"'), "not_an_object"),
    (_say("{}"), "no_reason"),
    ("/usr/bin/yes", "unparseable_output"),
])
def test_a_bad_local_keys_run_is_broken(fake, body, reason):
    fake.install(body)
    assert _rows() == [(None, "broken", reason)]


def test_a_bad_enrolled_run_is_broken_on_its_own_row(fake):
    fake.answer(ORG_A, ORG_B, ORG_C, a="exit 3", b=_say("[1]"))
    assert _rows() == [(ORG_A, "broken", "nonzero_exit"),
                       (ORG_B, "broken", "not_an_object"),
                       (ORG_C, "enrolled", "ok")]


def test_a_checker_that_cannot_start_is_broken(fake):
    fake.path.write_text("#!/bin/sh\n")
    fake.path.chmod(0o644)
    assert _rows() == [(None, "broken", "start_failed")]


def test_a_checker_that_closes_stdout_and_hangs_times_out(fake, monkeypatch):
    fake.install("exec >&-; /bin/sleep 30")
    monkeypatch.setattr(machine_status, "DEADLINE_S", 1.0)
    assert _rows() == [(None, "broken", "timeout")]


def test_a_checker_gone_before_its_input_is_still_answered(fake, monkeypatch):
    """The write fails with a broken pipe; what it printed still counts."""
    fake.path.write_text("#!/bin/sh\n" + _say('{"error":"x"}') + "\n")
    fake.path.chmod(0o755)
    real = machine_status.subprocess.Popen

    def exited(argv, *a, **kw):
        proc = real(argv, *a, **kw)
        if argv[0] == str(fake.path):
            proc.wait()
        return proc
    monkeypatch.setattr(machine_status.subprocess, "Popen", exited)
    assert _rows() == [(None, "broken", "x")]


def test_a_group_that_cannot_be_killed_does_not_hang_the_call(
        fake, tmp_path, monkeypatch):
    pid_file = tmp_path / "checker"
    fake.install(f"echo $$ > {shlex.quote(str(pid_file))}; exec /bin/sleep 30")
    monkeypatch.setattr(machine_status.checks_runtime, "_kill_group",
                        lambda proc: "no")
    monkeypatch.setattr(machine_status, "DEADLINE_S", 2.0)
    try:
        assert _rows() == [(None, "broken", "timeout")]
        # the call came back with the checker still running
        os.kill(int(pid_file.read_text()), 0)
    finally:
        os.kill(int(pid_file.read_text()), 9)


# ---- C5, I7: one deadline, and nothing left behind ---------------------------

def test_a_hung_checker_is_cut_and_its_whole_group_dies(fake, tmp_path,
                                                        monkeypatch):
    pid_file = tmp_path / "grandchild"
    fake.install(f"/bin/sleep 30 & echo $! > {shlex.quote(str(pid_file))}; "
                 "/bin/sleep 30; " + _say('{"error":"waited_for_it"}'))
    monkeypatch.setattr(machine_status, "DEADLINE_S", 3.0)
    assert _rows() == [(None, "broken", "timeout")]
    assert not _alive(int(pid_file.read_text()))


@pytest.mark.parametrize("redirect", ["", ">/dev/null 2>&1"],
                         ids=["holds stdout", "lets go of stdout"])
def test_a_child_an_answering_checker_leaves_behind_is_killed(
        fake, tmp_path, monkeypatch, redirect):
    pid_file = tmp_path / "grandchild"
    fake.install(
        f"/bin/sleep 30 {redirect} & echo $! > {shlex.quote(str(pid_file))}; "
        + _say('{"keys":null,"reason":"pin_missing"}'))
    # waiting for end of file would reach the deadline and read `timeout`
    monkeypatch.setattr(machine_status, "DEADLINE_S", 20.0)
    assert _rows() == [(None, "not_set_up", "pin_missing")]
    assert not _alive(int(pid_file.read_text()))


def test_an_org_cut_by_the_deadline_gets_its_row_and_others_keep_theirs(
        fake, monkeypatch):
    fake.answer(ORG_A, ORG_B,
                b="/bin/sleep 30; " + _say(_enrolled(True, "ok")))
    monkeypatch.setattr(machine_status, "DEADLINE_S", 3.0)
    assert _rows() == [(ORG_A, "enrolled", "ok"), (ORG_B, "broken", "timeout")]


def test_an_org_not_started_by_the_deadline_starts_nothing(fake, monkeypatch):
    orgs = [_org(i) for i in range(6)]
    fake.install(_say(_keys(*orgs)), {o: "/bin/sleep 30" for o in orgs})
    monkeypatch.setattr(machine_status, "DEADLINE_S", 3.0)
    assert _rows() == [(o, "broken", "timeout") for o in orgs]
    assert len(fake.calls()) == 1 + machine_status.MAX_PARALLEL


def test_at_most_four_orgs_run_at_once_and_rows_keep_the_answers_order(
        fake, tmp_path):
    d = tmp_path / "running"
    d.mkdir()
    q = shlex.quote(str(d))
    body = (f": > {q}/run.$$; /bin/ls {q} | /usr/bin/grep -c '^run\\.' "
            f">> {q}/peaks; /bin/sleep 0.3; /bin/rm {q}/run.$$; "
            + _say(_enrolled(True, "ok")))
    orgs = [_org(i) for i in (9, 2, 7, 1, 8, 3, 6, 4)]
    fake.install(_say(_keys(*orgs)), {o: body for o in orgs})
    assert [r[0] for r in _rows()] == orgs
    peaks = [int(x) for x in (d / "peaks").read_text().split()]
    assert max(peaks) <= 4 and max(peaks) > 1


def test_status_reads_the_checker_while_it_computes_the_rest(
        fake, tmp_path, capsys, monkeypatch):
    fake.answer(ORG_A)
    real = status_cmd._status_facts

    def facts(project_arg=None):
        for _ in range(1000):
            if fake.log.exists():
                break
            time.sleep(0.01)
        else:
            raise AssertionError("the checker had not started")
        return real(project_arg)
    monkeypatch.setattr(status_cmd, "_status_facts", facts)
    _rc, payload = _json_status(tmp_path, capsys)
    assert payload["machine"][0]["status"] == "enrolled"


def test_a_failing_status_still_waits_for_the_run(fake, monkeypatch):
    fake.answer(ORG_A)
    seen = []
    real = machine_status.start

    def spy():
        seen.append(real())
        return seen[-1]

    def boom(project_arg=None):
        raise RuntimeError("status failed")
    monkeypatch.setattr(machine_status, "start", spy)
    monkeypatch.setattr(status_cmd, "_status_facts", boom)
    with pytest.raises(RuntimeError, match="status failed"):
        status_cmd._status_world(None)
    assert not seen[0].thread.is_alive()


# ---- I5: a failure of the read never fails status -----------------------------

INTERNAL = [{"org": None, "status": "broken", "reason": "internal_error"}]


def test_a_read_that_raises_is_one_internal_error_row(
        fake, tmp_path, capsys, monkeypatch):
    fake.answer(ORG_A)
    rc_ok, _ = _json_status(tmp_path, capsys)

    def boom(*a, **kw):
        raise RuntimeError("defect")
    monkeypatch.setattr(machine_status, "_read_pinned", boom)
    capsys.readouterr()
    rc, payload = _json_status(tmp_path, capsys)
    assert payload["machine"] == INTERNAL
    assert rc == rc_ok
    assert "defect" not in capsys.readouterr().err


def test_a_thread_that_cannot_start_is_one_internal_error_row(
        fake, monkeypatch):
    fake.answer(ORG_A)

    def refuse(self):
        raise RuntimeError("can't start new thread")
    monkeypatch.setattr(machine_status.threading.Thread, "start", refuse)
    assert _rows() == [(None, "broken", "internal_error")]


def test_a_gate_that_raises_is_one_internal_error_row(monkeypatch):
    def boom():
        raise RuntimeError("defect")
    monkeypatch.setattr(machine_status.config, "tenant_scoped", boom)
    assert _rows() == [(None, "broken", "internal_error")]


# ---- the human render ---------------------------------------------------------

def _human(rows, tmp_path, capsys, monkeypatch, *, rich=False):
    monkeypatch.setattr(render, "supports_rich", lambda: rich)
    world = status_cmd._status_world(_project(tmp_path))
    if rows is None:
        world.pop("machine")
    else:
        world["machine"] = rows
    capsys.readouterr()
    (render.status._rich_status if rich
     else render.status._plain_status)(world)
    return capsys.readouterr().out


def _row(status, reason, org=None):
    return {"org": org, "status": status, "reason": reason}


@pytest.mark.parametrize("rich", [False, True])
@pytest.mark.parametrize("status,reason", [
    ("not_set_up", "binary_missing"), ("not_set_up", "unsupported_platform"),
    ("withheld", "tenant_scope")])
def test_a_machine_with_nothing_to_say_prints_what_it_printed_before(
        tmp_path, capsys, monkeypatch, status, reason, rich):
    before = _human(None, tmp_path, capsys, monkeypatch, rich=rich)
    after = _human([_row(status, reason)], tmp_path, capsys, monkeypatch,
                   rich=rich)
    assert after == before


@pytest.mark.parametrize("rich", [False, True])
def test_the_human_render_prints_one_line_per_row(tmp_path, capsys,
                                                  monkeypatch, rich):
    out = _human([_row("enrolled", "ok", ORG_A),
                  _row("not_set_up", "local_key_unknown", ORG_B),
                  _row("stale", "stale_view", ORG_C)],
                 tmp_path, capsys, monkeypatch, rich=rich)
    assert f"handsal: org {_short(ORG_A)} enrolled" in out
    assert f"handsal: org {_short(ORG_B)} not set up (local_key_unknown)" in out
    assert f"handsal: org {_short(ORG_C)} stale (stale_view)" in out
    assert ORG_A not in out and "uEi" not in out


def test_an_old_checker_is_told_to_update(tmp_path, capsys, monkeypatch):
    out = _human([_row("broken", "unsupported_command")], tmp_path, capsys,
                 monkeypatch)
    assert "handsal: broken (unsupported_command), update handsal" in out


def test_status_prints_the_row_it_read(fake, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(render, "supports_rich", lambda: False)
    fake.answer(ORG_A)
    cli.main(["status", "--project", _project(tmp_path)])
    assert f"handsal: org {_short(ORG_A)} enrolled" in capsys.readouterr().out


# ---- invariants ----------------------------------------------------------------

def _tree(root):
    return b"".join(p.read_bytes() for p in Path(root).rglob("*")
                    if p.is_file())


def test_daimon_keeps_no_copy_of_the_kid_or_the_org(fake, tmp_path, capsys):
    fake.answer(ORG_A)
    _json_status(tmp_path, capsys)
    home = config.checkpoint_dir().parent
    stored = _tree(home)
    assert ORG_A.encode() not in stored and KID.encode() not in stored


PKG = Path(machine_status.__file__).parent


def _imports(module):
    tree = ast.parse((PKG / module).read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names |= {a.name for a in node.names} | {node.module or ""}
        elif isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
    return names


def test_the_machine_status_never_proves_an_act():
    assert "machine_status" not in _imports("authority.py")
    source = (PKG / "machine_status.py").read_text(encoding="utf-8")
    assert "recheck_outcome" not in source


def test_only_machine_status_names_the_checker():
    found = []
    for path in sorted(PKG.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        found += [path.name for node in ast.walk(tree)
                  if isinstance(node, ast.Constant)
                  and isinstance(node.value, str)
                  and node.value.endswith("handsal-check")]
    assert found == ["machine_status.py"]


def test_no_test_can_reach_an_installed_checker(monkeypatch):
    """conftest points the path at nothing for the whole run."""
    monkeypatch.undo()  # as some tests do: the real path must not come back
    assert not os.path.exists(machine_status.CHECKER_PATH)
    assert "Application Support" not in machine_status.CHECKER_PATH
