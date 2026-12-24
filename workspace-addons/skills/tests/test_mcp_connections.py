"""Skills add-on, ORCH-4407: the account connectors switch, and the workspace's and admin's MCP servers with one
sign-in state per server (kept by orch) and the helper tools that get them."""

import json

from orch_skills import cli, model


def _item(data, name):
    return next(i for i in data["services"] if i["name"] == name)


def _by_id(data, item_id):
    return next(i for i in data["services"] if i["id"] == item_id)


SWITCH = "service:account:account-connectors"


def _ws_server(root, name, server):
    (root / ".orch" / "mcp.json").write_text(json.dumps({"schema": "orch.mcp/1", "servers": {name: server}}))


# ---- the switch ------------------------------------------------------------------------------------------------


def test_account_connectors_are_one_row_off_by_default(ws):
    row = _by_id(model.build(ws), SWITCH)
    assert row["name"] == "Claude account connectors" and row["from"] == "In your Claude account"
    assert row["on"] is False and row["can_off"] and row["switch"] == "setting"
    assert row["description"].startswith("Off for helpers here (claude.ai connectors)")
    assert "this workspace only" in row["scope"]


def test_a_person_turns_account_connectors_on_and_off(ws, capsys):
    from orch import adapters, mcplist

    assert cli.main(["--dir", str(ws), "act", "on", "--by", "human:Anna", "--json", "--", SWITCH]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["changed"] and out["item"]["on"]
    assert mcplist.account_connectors(ws) == "on"
    assert "ENABLE_CLAUDEAI_MCP_SERVERS" not in adapters.run_env("claude", ws)
    assert cli.main(["--dir", str(ws), "off", SWITCH, "--by", "human:Anna"]) == 0
    assert mcplist.account_connectors(ws) == "off"
    assert adapters.run_env("claude", ws)["ENABLE_CLAUDEAI_MCP_SERVERS"] == "false"


def test_a_helper_cannot_turn_account_connectors_on(ws, monkeypatch, capsys):
    from orch import mcplist

    monkeypatch.setenv("ORCH_RUN", "r_1")
    assert cli.main(["--dir", str(ws), "on", SWITCH, "--json"]) == 2
    assert mcplist.account_connectors(ws) == "off"


def test_account_services_found_by_check_show_as_off_while_the_switch_is_off(ws, monkeypatch):
    from orch_skills import signin

    seen = {"checked_at": "2026-12-18T10:00:00Z", "servers": {"claude.ai Gmail": "needs-sign-in"},
            "account": ["claude.ai Gmail"], "by": "Claude"}  # fmt: skip
    monkeypatch.setattr(signin, "read", lambda root: seen)
    gmail = next(i for i in model.build(ws)["services"] if i["server"] == "claude.ai Gmail")
    assert gmail["on"] is False and gmail["note"].startswith("Off for helpers here")
    assert gmail["problems"] == []  # no "needs a sign-in" while helpers do not get it anyway
    from orch import mcplist

    mcplist.set_account_connectors(ws, "on")
    gmail = next(i for i in model.build(ws)["services"] if i["server"] == "claude.ai Gmail")
    assert gmail["on"] is True and gmail["problems"]


# ---- the workspace's servers -----------------------------------------------------------------------------------


def test_a_workspace_server_names_the_tools_that_get_it_and_orchs_one_sign_in(ws, monkeypatch):
    """The sign-in record itself lives in orch's key store (tested in workspace/tests/test_mcpsignin.py): here
    the page only reads its one state per server."""
    from orch import mcplist, mcpsignin

    server = {"url": "https://docs.example.com/mcp"}
    _ws_server(ws, "docs", server)
    monkeypatch.setattr(mcplist, "oks", lambda root: {"docs": mcplist.version(server)})
    states = {"docs": None}
    monkeypatch.setattr(mcpsignin, "state", lambda root, name, source, srv: states[name])
    who = {"docs": None}
    monkeypatch.setattr(mcpsignin, "account", lambda root, name: who[name])
    row = _item(model.build(ws), "docs")
    assert row["where"] == "workspace" and row["reach"].startswith("Claude")
    assert row["signin"].startswith("Not signed in") and row["sign_in"] == "first"  # the row's own Sign in button
    assert row["actions"] == [] and row["problems"] == []  # orch keeps this sign-in: no Check through the tool
    states["docs"] = "signed-in"
    row = _item(model.build(ws), "docs")
    assert row["signin"] == "Signed in once with orch, for every helper tool" and row["signin_state"] == "connected"
    assert "sign_in" not in row
    who["docs"] = "anna@example.ch"
    assert _item(model.build(ws), "docs")["signin"] == "Signed in as anna@example.ch"
    states["docs"] = "again"
    row = _item(model.build(ws), "docs")
    assert row["signin_state"] == "needs-sign-in" and row["looks"][0]["fix"] == "Press Sign in again."
    assert row["sign_in"] == "again"


def test_a_program_with_its_own_browser_sign_in_is_marked(ws, monkeypatch):
    """ORCH-4622: orch cannot catch that sign-in, so the row says where it happens and asks for nothing."""
    from orch import mcplist, mcpsignin

    server = {"command": ["npx", "mcp-remote", "https://shop.example/mcp"], "signin": "computer"}
    _ws_server(ws, "shop", server)
    monkeypatch.setattr(mcplist, "oks", lambda root: {"shop": mcplist.version(server)})
    monkeypatch.setattr(mcpsignin, "state", lambda root, name, source, srv: None)
    row = _item(model.build(ws), "shop")
    assert row["signin"] == "Signs in on this computer" and row["signin_state"] == "own"
    assert row["problems"] == [] and row["looks"] == []


def test_a_new_workspace_server_says_it_waits_for_a_persons_ok(ws, monkeypatch):
    from orch import mcpsignin

    monkeypatch.setattr(mcpsignin, "state", lambda *a: None)
    _ws_server(ws, "files", {"command": "npx", "args": ["files-mcp"]})
    row = _item(model.build(ws), "files")
    assert row["looks"] and row["looks"][0]["say"] == "Helpers get it after a person's OK."
    assert "orch mcp ok files" in row["looks"][0]["fix"]


def test_a_server_names_its_blocked_tools_also_while_it_waits_for_the_ok(ws, monkeypatch):
    """ORCH-5410: orch mcp list, add and ok name them; a person who gives the OK from this page sees them too."""
    from orch import mcplist, mcpsignin

    monkeypatch.setattr(mcpsignin, "state", lambda *a: None)
    server = {"url": "https://drive.example/mcp", "blocked_tools": ["create_file", "files.delete"]}
    _ws_server(ws, "drive", server)
    row = _item(model.build(ws), "drive")
    assert row["blocked"] == "create_file, files.delete"
    assert row["looks"][0]["fix"] == "Blocked tools: create_file, files.delete. In your terminal: orch mcp ok drive."
    monkeypatch.setattr(mcplist, "oks", lambda root: {"drive": mcplist.version(server)})
    row = _item(model.build(ws), "drive")
    assert row["blocked"] == "create_file, files.delete" and row["looks"] == []
    _ws_server(ws, "drive", {"url": "https://drive.example/mcp"})
    assert "blocked" not in _item(model.build(ws), "drive")


def test_reach_words_from_adapter_data():
    from orch import mcplist

    reach = mcplist.handover_reach(["claude", "codex", "copilot", "generic"])
    assert reach["Claude"] == "yes" and reach["Codex"] == "yes"
    assert reach["Copilot"] == "version"  # only a version that has the start option
    assert list(reach.values()).count("no") == 1  # a generic command gets no list
