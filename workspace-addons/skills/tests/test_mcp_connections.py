"""Skills add-on, ORCH-4407: the account connectors switch, and the workspace's and admin's MCP servers with one
sign-in state per server (kept by orch) and the helper tools that get them."""

import contextlib
import json

import pytest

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
    assert row["looks"] and row["looks"][0]["say"] == "Helpers get it after your OK."
    assert row["looks"][0]["fix"] == "It is a program on this computer: npx files-mcp."
    assert row["waits"] is True  # ORCH-6733: its panel names no helper tool as seeing it yet
    assert "reach" not in row


def test_the_allow_button_says_yes_to_exactly_what_the_page_shows(ws, monkeypatch):
    """ORCH-6599: the row carries the short version `orch mcp ok --seen` asks for; a changed server is another one."""
    from orch import mcplist, mcpsignin

    monkeypatch.setattr(mcpsignin, "state", lambda *a: None)
    server = {"url": "https://wiki.example.invalid/mcp"}
    _ws_server(ws, "wiki", server)
    row = _item(model.build(ws), "wiki")
    assert row["allow"] == {"server": "wiki", "seen": mcplist.short(mcplist.version(server))}
    assert row["looks"][0]["fix"] == "It is a web service at wiki.example.invalid/mcp."
    _ws_server(ws, "wiki", {"url": "https://other.example.invalid/mcp"})
    assert _item(model.build(ws), "wiki")["allow"]["seen"] != row["allow"]["seen"]
    monkeypatch.setattr(mcplist, "oks", lambda root: {"wiki": mcplist.version(server)})
    _ws_server(ws, "wiki", server)
    assert "allow" not in _item(model.build(ws), "wiki")


@pytest.mark.parametrize(
    "server, shown, left_out",
    [
        ({"url": "https://wiki.example.invalid/mcp?key=abc"}, "at wiki.example.invalid. ", "key=abc"),
        ({"url": "https://wiki.example.invalid/s/q7Zk2VbX9tRm4LpW8sYd/mcp"}, "at wiki.example.invalid. ", "q7Zk2"),
        ({"command": "npx", "args": ["crm", "q7Zk2VbX9tRm4LpW8sYd3Hc"]}, "on this computer. ", "q7Zk2"),
        ({"command": "npx", "args": ["w", "--token", "ghp_" + "aB3dE5fG7hJ9" * 3]}, "on this computer. ", "ghp_"),
    ],
)
def test_no_allow_for_what_the_page_does_not_show_whole(ws, monkeypatch, server, shown, left_out):
    """ORCH-6599: a yes on the page is only for the whole address or command; else the terminal shows it."""
    from orch import mcpsignin

    monkeypatch.setattr(mcpsignin, "state", lambda *a: None)
    _ws_server(ws, "wiki", server)
    row = _item(model.build(ws), "wiki")
    fix = row["looks"][0]["fix"]
    assert "allow" not in row and shown in fix and left_out not in fix
    assert "orch mcp list" in fix and "orch mcp ok wiki" in fix


def test_no_allow_when_the_look_for_a_key_fails(ws, monkeypatch):
    from orch import mcpimport, mcpsignin

    def broken(*a, **k):
        raise OSError("stored keys not readable")

    monkeypatch.setattr(mcpsignin, "state", lambda *a: None)
    monkeypatch.setattr(mcpimport, "holds_key", broken)
    _ws_server(ws, "crm", {"command": "npx", "args": ["crm-mcp"]})
    row = _item(model.build(ws), "crm")
    assert "allow" not in row and "crm-mcp" not in row["looks"][0]["fix"]


def test_no_allow_for_a_stored_key_in_a_command(ws, monkeypatch):
    from orch import mcpsignin, secretscan

    monkeypatch.setattr(mcpsignin, "state", lambda *a: None)
    find = secretscan.find
    # orch's scan also knows the keys stored here when it gets the workspace
    monkeypatch.setattr(
        secretscan,
        "find",
        lambda text, root=None, **k: ["stored"] if root and "plainword" in text else find(text, root, **k),
    )
    _ws_server(ws, "crm", {"command": "npx", "args": ["crm", "plainword"]})
    row = _item(model.build(ws), "crm")
    assert "allow" not in row and "plainword" not in row["looks"][0]["fix"]


def test_no_allow_when_the_service_changed_between_two_reads(ws, monkeypatch):
    from orch import mcplist, mcpsignin

    monkeypatch.setattr(mcpsignin, "state", lambda *a: None)
    _ws_server(ws, "wiki", {"url": "https://wiki.example.invalid/mcp"})
    old = mcplist.entries(ws)
    _ws_server(ws, "wiki", {"url": "https://other.example.invalid/mcp"})
    monkeypatch.setattr(mcplist, "entries", lambda root: old)
    assert "allow" not in _item(model.build(ws), "wiki")


def test_a_program_the_relay_admin_shared_says_what_waits(ws, monkeypatch):
    """ORCH-5831: it runs on this computer, so a person here says yes once."""
    from orch import mcplist, mcpsignin, net

    monkeypatch.setattr(mcpsignin, "state", lambda *a: None)
    kept = {}  # the key store's record (outside the folder)
    monkeypatch.setattr(mcplist, "_record", lambda root: dict(kept))
    monkeypatch.setattr(mcplist, "_write_record", lambda root, rec: kept.update(rec))
    monkeypatch.setattr(mcplist, "_record_lock", lambda root: contextlib.nullcontext())  # its lock is there too
    servers = {"crm": {"command": "npx", "args": ["crm-mcp"]}}
    sec = net.secrets_dir(ws)
    sec.mkdir(parents=True, exist_ok=True)
    (sec / "mcp.json").write_text(json.dumps({"mcpServers": servers}))
    mcplist.record_admin(ws, servers)
    row = _item(model.build(ws), "crm")
    assert row["looks"][0]["say"] == "Your relay admin shared this program. It runs here after your OK."
    assert (
        row["looks"][0]["fix"] == "It is a program on this computer: npx crm-mcp." and row["allow"]["server"] == "crm"
    )
    mcplist.approve(ws, "crm", checked=True)
    assert _item(model.build(ws), "crm")["looks"] == []


def test_a_server_with_the_team_sign_in_offers_no_sign_in(ws, monkeypatch):
    """ORCH-5192: the relay admin signed in once; the workspace only sees who did, and turns it off for itself."""
    from orch import mcplist, net

    kept = {}
    monkeypatch.setattr(mcplist, "_record", lambda root: dict(kept))
    monkeypatch.setattr(mcplist, "_write_record", lambda root, rec: kept.update(rec))
    monkeypatch.setattr(mcplist, "_record_lock", lambda root: contextlib.nullcontext())
    _ws_server(ws, "crm", {"url": "https://own.example/mcp"})
    mcplist.record_admin(ws, {}, {"crm": {"label": "Customer list"}})
    assert _item(model.build(ws), "crm")["where"] == "workspace"  # no relay here: nothing about it shows
    net.secrets_dir(ws).mkdir(parents=True, exist_ok=True)
    (net.secrets_dir(ws) / "relay.json").write_text("{}")
    mcplist.block(ws, "crm", ["delete_customer"])
    (row,) = [i for i in model.build(ws)["services"] if i.get("server") == "crm"]
    assert (row["name"], row["where"]) == ("Customer list", "admin")
    assert (row["signin"], row["signin_state"]) == ("Signed in by your relay admin", "connected")
    assert "sign_in" not in row and row["looks"] == [] and row["blocked"] == "delete_customer"
    assert "instead of this workspace's own" in row["description"] and "own.example" not in json.dumps(row)
    assert model._on_orch_list(ws, row) and model._mark(ws, "crm", True)
    assert not next(i for i in model.build(ws)["services"] if i.get("server") == "crm")["on"]


def test_a_server_names_its_blocked_tools_also_while_it_waits_for_the_ok(ws, monkeypatch):
    """ORCH-5410: orch mcp list, add and ok name them; a person who gives the OK from this page sees them too."""
    from orch import mcplist, mcpsignin

    monkeypatch.setattr(mcpsignin, "state", lambda *a: None)
    server = {"url": "https://drive.example/mcp", "blocked_tools": ["create_file", "files.delete"]}
    _ws_server(ws, "drive", server)
    row = _item(model.build(ws), "drive")
    assert row["blocked"] == "create_file, files.delete"
    assert row["looks"][0]["fix"] == (
        "It is a web service at drive.example/mcp. Blocked tools: create_file, files.delete."
    )
    monkeypatch.setattr(mcplist, "oks", lambda root: {"drive": mcplist.version(server)})
    row = _item(model.build(ws), "drive")
    assert row["blocked"] == "create_file, files.delete" and row["looks"] == []
    _ws_server(ws, "drive", {"url": "https://drive.example/mcp"})
    assert "blocked" not in _item(model.build(ws), "drive")


def test_a_server_with_sign_in_scopes_is_looked_at_in_the_terminal(ws, monkeypatch):
    """ORCH-4563: the page does not name the scopes, so it offers no Allow for them (orch mcp list shows them)."""
    from orch import mcpsignin

    monkeypatch.setattr(mcpsignin, "state", lambda *a: None)
    _ws_server(ws, "drive", {"url": "https://drive.example/mcp", "scopes": ["drive.readonly"]})
    row = _item(model.build(ws), "drive")
    assert "allow" not in row and "orch mcp list" in row["looks"][0]["fix"]


def test_reach_words_from_adapter_data():
    from orch import mcplist

    reach = mcplist.handover_reach(["claude", "codex", "copilot", "generic"])
    assert reach["Claude"] == "yes" and reach["Codex"] == "yes"
    assert reach["Copilot"] == "version"  # only a version that has the start option
    assert list(reach.values()).count("no") == 1  # a generic command gets no list


# ---- off here counts for every helper tool (ORCH-5364) ---------------------------------------------------------


def test_turn_off_takes_a_workspace_server_from_every_helper_tool(ws, tmp_path, monkeypatch):
    """The page's switch sets orch's own mark, so the handover leaves the server out for every tool: Claude,
    and Codex and Copilot too, which have no switch of their own for it."""
    from orch import adapters, keystore, mcplist, runs

    server = {"url": "https://stock.example/mcp"}
    _ws_server(ws, "stock", server)
    kept = {"mcp": {"ok": {"stock": mcplist.version(server)}}}  # the key store's record, kept here
    monkeypatch.setattr(keystore, "record_read", lambda root, name: kept.get(name))
    monkeypatch.setattr(keystore, "record_write", lambda root, name, value: kept.__setitem__(name, value))
    monkeypatch.setattr(mcplist, "_record_lock", lambda root: contextlib.nullcontext())  # and its lock
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "nocodex"))
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path / "nocopilot"))
    monkeypatch.setattr(adapters, "_help_text", lambda b: "--additional-mcp-config --disable-mcp-server")

    def got(tool, argv):
        out, _ = mcplist.hand_over(ws, tool, argv, "r_1")
        if tool == "codex":
            return "stock" in " ".join(out)
        return "stock" in json.loads((runs.run_dir(ws) / "mcp-r_1.json").read_text())["mcpServers"]

    starts = {
        "claude": ["claude", "-p", "--", "x"],
        "codex": ["codex", "exec", "--", "x"],
        "copilot": ["copilot", "--autopilot"],
    }
    assert all(got(t, list(a)) for t, a in starts.items())
    row = _item(model.build(ws), "stock")
    assert row["on"] and row["can_off"] and row["reach"].startswith("Claude")
    res = model.turn(ws, "service:workspace:stock", on=False)
    row = res["item"]
    assert res["changed"] and not row["on"] and row["can_off"]
    assert "reach" not in row and "reach_not" not in row and "note" not in row  # it names no tool that gets it
    assert not any(got(t, list(a)) for t, a in starts.items())
    kept["mcp"].pop("off")  # turned off before orch kept a mark: only Claude's deny rule is there
    row = _item(model.build(ws), "stock")
    assert not row["on"] and row["can_off"] and "reach" not in row
    assert not any(got(t, list(a)) for t, a in starts.items())
    res = model.turn(ws, "service:workspace:stock", on=True)
    assert res["changed"] and res["item"]["on"] and res["item"]["reach"].startswith("Claude")
    assert all(got(t, list(a)) for t, a in starts.items())


def test_a_tools_own_server_is_off_for_helpers_while_they_get_only_orchs_list(ws, monkeypatch):
    """workspace.tool_mcp off (the default): a helper run does not get the tool's own servers, so the row is off
    and says why; with the setting on it is a server helpers get, with its switch."""
    from orch import inventory, mcplist

    conns = [
        {"name": "mine", "source": "harness", "command": "npx", "host": None, "state": "unknown", "shadowed": False}
    ]
    monkeypatch.setattr(inventory, "connections", lambda root, **kw: (conns, {}))
    row = _item(model.build(ws), "mine")
    assert row["on"] is False and not row["can_off"]
    assert row["note"].startswith("Off for helpers here") and "orch mcp import" in row["note"]
    mcplist.set_tool_mcp(ws, "on")
    row = _item(model.build(ws), "mine")
    assert row["on"] is True and row["can_off"] and "note" not in row


# ---- Apps in Chat (ORCH-4673) ------------------------------------------------------------------------------------


def _with_app(ws, monkeypatch, *addresses):
    from orch import mcpapps

    _ws_server(ws, "crm", {"command": "crm-server"})
    at = {"source": "workspace", "where": "crm-server"}
    monkeypatch.setattr("orch.mcpsignin.target", lambda root, name: dict(at))
    mcpapps.keep(ws, "crm", "<p>hi</p>", {"csp": {"connectDomains": list(addresses)}}, [], at=at)
    return _by_id(model.build(ws), "service:workspace:crm")


def test_a_service_without_an_app_has_no_switch_for_it(ws):
    _ws_server(ws, "crm", {"command": "crm-server"})
    assert "apps" not in _by_id(model.build(ws), "service:workspace:crm")


def test_a_person_says_whether_an_app_shows_without_asking(ws, monkeypatch, capsys):
    row = _with_app(ws, monkeypatch, "https://maps.example.org")
    assert row["apps"]["on"] is False and row["apps"]["addresses"] == ["https://maps.example.org"]
    target = "apps:crm:" + row["apps"]["code"]

    def click(verb, by="human:Anna", target=target):
        code = cli.main(["--dir", str(ws), "act", verb, "--by", by, "--json", "--", target])
        return code, json.loads(capsys.readouterr().out)

    code, out = click("apps-on", by="agent:claude")
    assert code == 2 and "Only a person" in out["error"]
    code, out = click("apps-on")
    assert code == 0 and out["changed"] is True
    assert _by_id(model.build(ws), "service:workspace:crm")["apps"]["on"] is True
    assert click("apps-on")[1]["changed"] is False
    assert cli._history(ws)[0]["what"] == "apps-on"
    _with_app(ws, monkeypatch, "https://new.example.org")  # an address the person has not seen
    apps = _by_id(model.build(ws), "service:workspace:crm")["apps"]
    assert apps["on"] is True and apps["new"] == ["https://new.example.org"]  # the yes does not cover it
    code, out = click("apps-on")
    assert code == 2 and "another address" in out["error"]
    assert click("apps-off")[1]["changed"] is True  # taken back, whatever address came since
    assert _by_id(model.build(ws), "service:workspace:crm")["apps"]["on"] is False
    for bad in ("apps:crm", "service:workspace:crm", "apps:../x:" + "0" * 16):
        assert click("apps-on", target=bad)[0] == 2


def test_a_helper_cannot_allow_an_app(ws, monkeypatch, capsys):
    row = _with_app(ws, monkeypatch)
    monkeypatch.setenv("ORCH_RUN", "r_1")
    target = "apps:crm:" + row["apps"]["code"]
    assert cli.main(["--dir", str(ws), "act", "apps-on", "--by", "human:Anna", "--json", "--", target]) == 2
    assert _by_id(model.build(ws), "service:workspace:crm")["apps"]["on"] is False
