"""#1461: the admission epoch is readable from outside `peer_messages`, the
same value on every surface (host API, MCP, CLI). A transport that holds
messages reads it to know when to offer them again."""
import json

from daimon_briefing import api, cli, peer_messages
from daimon_briefing.mcp import server as mcp_server
from tests.test_peer_messages import admit

EPOCH = "peer-admission-4"


def test_the_api_reads_the_epoch_admit_stamps_on_its_decisions():
    got = api.admission_epoch()
    assert got == EPOCH == peer_messages.ADMISSION_EPOCH
    decision = admit("signed.act", b"x")
    assert decision.epoch == got
    assert "admission_epoch" in api.__all__


def _call(name, arguments=None):
    return mcp_server._handle_tools_call({"name": name,
                                          "arguments": arguments or {}})


def test_the_mcp_tool_is_listed_read_only_and_takes_no_argument():
    tools = {t["name"]: t for t in mcp_server._tool_descriptors()}
    tool = tools["daimon_admission_epoch"]
    assert tool["annotations"]["readOnlyHint"] is True
    assert tool["inputSchema"] == {"type": "object", "properties": {}}


def test_the_mcp_tool_answers_the_same_epoch():
    out = _call("daimon_admission_epoch")
    assert out["isError"] is False
    assert json.loads(out["content"][0]["text"]) == {"admission_epoch": EPOCH}


def test_the_cli_prints_the_same_epoch(capsys):
    assert cli.main(["request", "admission-epoch"]) == 0
    assert capsys.readouterr().out.strip() == EPOCH


def test_the_cli_json_form_is_the_mcp_payload(capsys):
    assert cli.main(["request", "admission-epoch", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"admission_epoch": EPOCH}
