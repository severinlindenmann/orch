"""A model gateway account (ORCH-2795, gateway.py): set up from the CLI with the token on stdin (never a word on the
command line, never in accounts.json), picked like any other account (order, kinds of work, limits), and checked
with one tiny message. Against a local stand-in that answers like the Databricks AI Gateway."""

import base64
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import jrun

from orch_usage import gateway, routing, store

TOKEN = "dapi" + "0123456789abcdef" * 2  # the shape of a Databricks token; made up
ENDPOINTS = ["gw-sonnet-4-5", "gw-haiku-4-5", "gw-opus-4-5", "gw-opus-4"]
CLIENT_ID, SECRET = (
    "4f1c0e2a-1111-2222-3333-444455556666",
    "dose" + "a1b2c3d4" * 4,
)  # a service principal; made up
BASIC = base64.b64encode(f"{CLIENT_ID}:{SECRET}".encode()).decode()


class StandIn:
    def __init__(self):
        self.seen = []
        self.listed = None  # names for the Anthropic model list (GET .../v1/models); None: not there
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _ok(self):
                return self.headers.get("Authorization") == "Bearer " + TOKEN

            def do_GET(self):
                outer.seen.append(("GET", self.path))
                if not self._ok():
                    return self._send(401, {})
                if self.path.endswith("/v1/models") and outer.listed is not None:
                    return self._send(200, {"data": [{"type": "model", "id": n} for n in outer.listed]})
                self._send(200, {"endpoints": [{"name": n} for n in ENDPOINTS]})

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.path == "/oidc/v1/token":  # a service principal's OAuth sign-in (ALTY-59)
                    outer.seen.append(("POST", self.path, None))
                    if self.headers.get("Authorization") != "Basic " + BASIC:
                        return self._send(
                            401,
                            {"error": "invalid_client", "error_description": "Client authentication failed"},
                        )
                    return self._send(
                        200, {"access_token": TOKEN, "token_type": "Bearer", "expires_in": 3600}
                    )
                body = json.loads(raw or b"{}")
                outer.seen.append(("POST", self.path, body.get("model")))
                if not self._ok():
                    return self._send(401, {})
                if body.get("model") not in (outer.listed or ENDPOINTS):
                    return self._send(404, {})
                self._send(200, {"type": "message", "model": body["model"], "content": []})

            def _send(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.host = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def standin():
    s = StandIn()
    yield s
    s.close()


def _key_store_here(monkeypatch):
    """TEST-ONLY (as the core's tests/conftest.py _legacy_trust): the workspace sits in pytest's temp folder, which
    the real pairing refuses for a key store; its orch home is the test's ORCH_HOME (isolated_orch_home)."""
    import os
    from pathlib import Path

    from orch import home as orch_home
    from orch import winacl

    def test_home(root):
        home = Path(os.environ["ORCH_HOME"])
        home.mkdir(parents=True, exist_ok=True)
        os.chmod(home, 0o700)
        winacl.allow_home(home)
        return home

    monkeypatch.setattr(orch_home, "guarded_home", test_home)


@pytest.fixture
def setup(cli, ws, standin, monkeypatch, no_switcher):
    monkeypatch.setattr("orch.tickets.agent_tool", lambda: None)  # a person in a terminal, not a helper
    _key_store_here(monkeypatch)

    def go(label="Databricks EU", token=TOKEN, *extra):
        monkeypatch.setattr("sys.stdin", io.StringIO(token + "\n"))
        return cli("gateway", label, "--url", standin.host, "--token", "-", "--json", *extra)

    return go


def _helper_tool(ws):
    return gateway.tool(ws)


def req(ws, **kw):
    tool = _helper_tool(ws)
    return {
        "schema": "orch.before-start/1",
        "ticket": "t_aaaaaa",
        "key": "X-1",
        "title": "Some work",
        "parent": None,
        "manager": False,
        "chat": False,
        "ext": {},
        "by": "agent:automation",
        "mode": None,
        "agent": "main-tool",
        "agents": ["main-tool", tool],
        "model": None,
        "chosen": {"agent": False, "model": False},
        **kw,
    }


def test_the_gateway_is_set_up_with_the_token_in_the_key_store_only(setup, ws, standin):
    from orch import keystore

    code, out, err = setup()
    assert code == 0, err
    data = json.loads(out)
    acc = data["account"]
    assert data["added"] is True and data["check"]["ok"] is True
    assert acc["provider"] == "databricks" and acc["type"] == "api-key" and acc["tool"] == _helper_tool(ws)
    assert acc["gateway"] == {"keyname": "usage-gateway-" + acc["id"][2:], "kind": "databricks"}
    # the key store holds the address, the token and the newest model of each family the workspace lists
    from orch import gateway as core

    cfg = core.read(ws, acc["gateway"]["keyname"])
    assert cfg["url"] == standin.host + "/ai-gateway/anthropic" and cfg["token"] == TOKEN
    assert cfg["models"] == {"opus": "gw-opus-4-5", "sonnet": "gw-sonnet-4-5", "haiku": "gw-haiku-4-5"}
    assert cfg["headers"] == {"x-databricks-use-coding-agent-mode": "true"}
    assert any(r["name"] == acc["gateway"]["keyname"] for r in keystore.list_keys(ws))
    # Usage's own files: never the token or the address
    for p in store.usage_dir(ws).iterdir():
        if p.is_file():
            text = p.read_text(encoding="utf-8", errors="replace")
            assert TOKEN not in text and "127.0.0.1" not in text, p
    assert TOKEN not in out + err
    assert ("POST", "/ai-gateway/anthropic/v1/messages", "gw-haiku-4-5") in standin.seen


def test_the_token_is_never_taken_from_the_command_line(setup, cli, ws, standin):
    code, _, err = cli("gateway", "Databricks EU", "--url", standin.host, "--token", TOKEN)
    assert code == 2 and "Never put the token on the command line" in err and TOKEN not in err
    assert not store.load(ws)["accounts"]


def test_a_helper_cannot_set_up_a_gateway(setup, monkeypatch):
    monkeypatch.setenv("ORCH_RUN", "r_1")
    code, out, _ = setup()
    assert code == 2 and "A person sets up a gateway" in out


def test_a_wrong_token_is_saved_and_the_check_says_what_to_do(setup, ws):
    code, out, _ = setup(
        "Databricks EU", "dapi" + "f" * 32, "--opus", "gw-opus-4-5", "--haiku", "gw-haiku-4-5"
    )
    assert code == 0
    r = json.loads(out)["check"]
    assert r["ok"] is False and "refused the token (401)" in r["fact"] and r["next"]


def test_without_a_model_list_the_person_names_the_models(setup, ws):
    code, out, _ = setup("Databricks EU", "dapi" + "f" * 32)  # the list is refused with this token
    assert code == 2 and "Name them: --opus" in out
    assert not store.load(ws)["accounts"]  # nothing half saved


def test_setting_it_again_keeps_the_account_and_changes_the_key(setup, ws, cli, monkeypatch):
    from orch import gateway as core

    setup()
    code, out, _ = setup("Databricks EU", TOKEN, "--sonnet", "gw-sonnet-4-5")
    assert code == 0 and json.loads(out)["added"] is False
    accs = store.load(ws)["accounts"]
    assert len(accs) == 1
    assert core.read(ws, accs[0]["gateway"]["keyname"])["models"]["sonnet"] == "gw-sonnet-4-5"


def test_check_says_whether_each_gateway_answers(setup, cli, ws, standin):
    code, out, _ = cli("check", "--json")
    assert code == 0 and json.loads(out)["checks"] == []
    setup()
    code, out, _ = cli("check")
    assert code == 0 and out.startswith("ok       Databricks EU: 127.0.0.1 answers with gw-haiku-4-5.")
    standin.close()
    code, out, _ = cli("check", "Databricks EU")
    assert code == 3 and "problem  Databricks EU: 127.0.0.1 could not be reached" in out


# ---------------------------------------------------------------- picked like the other accounts


def test_usage_picks_the_gateway_by_its_place_and_names_its_key(setup, ws):
    setup()
    acc = store.load(ws)["accounts"][0]
    ans = routing.decide(ws, req(ws))
    assert ans == {
        "go": True,
        "account": "Databricks EU",
        "agent": _helper_tool(ws),
        "keyname": acc["gateway"]["keyname"],
        "say": "Runs on Databricks EU for Helpers.",
    }
    ans = routing.decide(ws, req(ws, model="fable"))
    assert ans["model"] == "opus"  # the gateway names opus, sonnet and haiku


def test_the_gateway_only_serves_its_kinds_of_work_and_stops_at_its_limit(setup, ws, cli):
    setup("Databricks EU", TOKEN, "--for", "reviews", "--limit", "$5")
    assert "keyname" not in routing.decide(ws, req(ws))  # Helpers: not allowed on it
    crew = {"factory": {"role": "crew", "order": "t_bbbbbb", "task": "x", "crew_role": "reviewer"}}
    assert "keyname" in routing.decide(ws, req(ws, ext=crew))
    log = ws / ".orch" / "run" / "helper-spend.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(json.dumps({"t": store.now(), "id": "r:1", "account": "Databricks EU", "usd": 5.2}) + "\n")
    ans = routing.decide(ws, req(ws, ext=crew))
    assert ans["go"] is False and "Databricks EU reached $5 (month)" in ans["why"]
    listed = jrun(cli, "list")[1]["accounts"][0]
    assert listed["use"]["month"]["spent"] == 5.2  # the spend of helper runs on it counts in Usage


def test_a_gateway_set_up_in_another_workspace_is_not_picked_here(setup, ws, monkeypatch):
    from orch import keystore

    setup()
    name = store.load(ws)["accounts"][0]["gateway"]["keyname"]
    keystore.remove(ws, name)  # as in a workspace whose key store does not hold it
    assert "keyname" not in routing.decide(ws, req(ws))


def test_a_switched_off_gateway_is_not_picked(setup, ws, cli):
    setup()
    assert cli("off", "Databricks EU")[0] == 0
    assert "keyname" not in routing.decide(ws, req(ws))


def test_a_gateway_account_without_its_key_name_cannot_be_read(ws, no_switcher, cli):
    jrun(cli, "list")
    p = store.usage_dir(ws) / "accounts.json"
    bad = {
        "id": "a_gw0001",
        "label": "Broken",
        "type": "api-key",
        "provider": "databricks",
        "tool": "x",
        "gateway": {"keyname": "../x"},
        "on": True,
        "order": 1,
        "rule": store.empty_rule(),
    }
    p.write_text(json.dumps({"schema": store.SCHEMA, "accounts": [bad]}))
    assert store.load(ws)["unreadable"] == 1


# ---------------------------------------------------------------- the Usage page: Save (form on stdin), Check


def _page(ws):
    from orch_usage import cli as cli_mod
    from orch_usage import page

    return page.build(cli_mod.gather(ws), ws)


def _save(cli, monkeypatch, item, rev, form):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(form)))
    return cli("act", "save", "--value", rev, "--by", "human:owner", "--", item)


def test_the_page_adds_a_gateway_with_the_token_on_stdin_only(setup, cli, ws, standin, monkeypatch):
    m = _page(ws)
    new = m["gateway_new"]
    form = {"label": "Databricks EU", "url": standin.host, "token": TOKEN, "for": ["code"], "limit": "50"}
    code, out, err = _save(cli, monkeypatch, new["item"], new["revision"], form)
    assert code == 0, out + err
    ans = json.loads(out)
    assert ans["saved"] is True and ans["check"]["ok"] is True and len(ans["revision"]) == 64
    assert TOKEN not in out + err
    m = _page(ws)
    gw = next(a for a in m["accounts"] if a.get("gateway"))
    assert gw["label"] == "Databricks EU" and gw["for"] == ["code"] and gw["limits"][0]["value"] == 50
    assert gw["gateway"]["here"] is True and gw["gateway"]["check"]["ok"] is True
    assert TOKEN not in json.dumps(m) and "127.0.0.1:" not in json.dumps(m["accounts"])
    # an old page (before this gateway was added) cannot add another one blindly
    code, out, err = _save(cli, monkeypatch, new["item"], new["revision"], {**form, "label": "Second"})
    assert code == 2 and "Reload it" in out + err
    # a new token for the same gateway, from its own card
    code, out, _ = _save(
        cli, monkeypatch, gw["gateway"]["item"], m["gateway_new"]["revision"], {"token": TOKEN}
    )
    assert code == 0 and json.loads(out)["added"] is False


def test_a_helper_cannot_save_a_gateway_from_the_page_path(setup, cli, ws, monkeypatch):
    new = _page(ws)["gateway_new"]
    monkeypatch.setenv("ORCH_RUN", "r_1")
    code, out, err = _save(
        cli, monkeypatch, new["item"], new["revision"], {"label": "X", "url": "https://x", "token": TOKEN}
    )
    assert code == 2 and "A person sets up a gateway" in out + err


def test_the_page_check_keeps_the_last_result_for_the_card(setup, cli, ws, standin):
    setup()
    acc = store.load(ws)["accounts"][0]
    standin.close()
    code, _, _ = cli("act", "check", "--by", "human:owner", "--", acc["id"])
    assert code == 0  # the click worked; the result is on the card
    gw = _page(ws)["accounts"][0]["gateway"]
    assert gw["check"]["ok"] is False and "could not be reached" in gw["check"]["fact"]


# ---------------------------------------------------------------- ALTY-59: the gateway's model list, allowed models

UC = [
    "system.ai.claude-haiku-4-5",
    "system.ai.claude-haiku-5-5",
    "system.ai.claude-opus-5",
    "system.ai.claude-opus-5-5",
]
UC += ["system.ai.claude-sonnet-4-6", "system.ai.claude-sonnet-5-5"]


def test_the_models_come_from_the_gateways_own_list(setup, ws, standin):
    from orch import gateway as core

    standin.listed = UC
    code, out, err = setup()
    assert code == 0, out + err
    acc = json.loads(out)["account"]
    assert json.loads(out)["check"]["ok"] is True
    cfg = core.read(ws, acc["gateway"]["keyname"])
    assert cfg["models"] == {
        "opus": "system.ai.claude-opus-5-5",
        "sonnet": "system.ai.claude-sonnet-5-5",
        "haiku": "system.ai.claude-haiku-5-5",
    }
    assert ("GET", "/ai-gateway/anthropic/v1/models") in standin.seen


def test_only_allowed_models_are_picked_and_a_pick_outside_them_is_refused(setup, ws, standin):
    from orch import gateway as core

    standin.listed = UC
    allow = ["--allow", "system.ai.claude-opus-5", "system.ai.claude-haiku-4-5,system.ai.claude-sonnet-4-6"]
    code, out, err = setup("Databricks EU", TOKEN, *allow)
    assert code == 0, out + err
    keyname = json.loads(out)["account"]["gateway"]["keyname"]
    cfg = core.read(ws, keyname)
    assert cfg["allowed"] == [
        "system.ai.claude-opus-5",
        "system.ai.claude-haiku-4-5",
        "system.ai.claude-sonnet-4-6",
    ]
    assert cfg["models"] == {
        "opus": "system.ai.claude-opus-5",
        "sonnet": "system.ai.claude-sonnet-4-6",
        "haiku": "system.ai.claude-haiku-4-5",
    }
    code, out, _ = setup("Databricks EU", TOKEN, "--opus", "system.ai.claude-opus-5-5")
    assert code == 2 and "not one of the allowed models" in out
    assert core.read(ws, keyname)["models"]["opus"] == "system.ai.claude-opus-5"  # nothing changed
    code, out, _ = setup("Databricks EU", TOKEN, "--allow", "all", "--opus", "system.ai.claude-opus-5-5")
    assert code == 0
    cfg = core.read(ws, keyname)
    assert cfg["allowed"] == [] and cfg["models"]["opus"] == "system.ai.claude-opus-5-5"


def test_a_kept_name_the_gateway_does_not_list_any_more_is_picked_again(setup, ws, standin):
    from orch import gateway as core

    setup()  # the older endpoint names (the gateway had no model list then)
    standin.listed = UC
    code, _, _ = setup("Databricks EU", TOKEN)
    assert code == 0
    acc = store.load(ws)["accounts"][0]
    assert core.read(ws, acc["gateway"]["keyname"])["models"]["opus"] == "system.ai.claude-opus-5-5"


def test_models_lists_the_gateways_names_with_the_picked_and_not_allowed_ones(setup, cli, ws, standin):
    standin.listed = UC
    setup("Databricks EU", TOKEN, "--allow", "system.ai.claude-opus-5-5", "system.ai.claude-haiku-5-5")
    code, out, err = cli("gateway", "Databricks EU", "--models")
    assert code == 0, out + err
    assert "  system.ai.claude-opus-5-5  (opus)" in out
    assert "  system.ai.claude-sonnet-5-5  (not allowed)" in out
    assert TOKEN not in out
    code, out, _ = cli("gateway", "Databricks EU", "--models", "--json")
    data = json.loads(out)
    assert data["models"] == UC and data["picked"]["haiku"] == "system.ai.claude-haiku-5-5"
    code, out, err = cli("gateway", "Unknown", "--models")
    assert code == 2 and "--url" in out + err


@pytest.mark.parametrize("principal", [False, True])
def test_models_of_another_address_never_get_the_saved_sign_in(
    setup, cli, ws, standin, monkeypatch, principal
):
    """ORCH-5540: a helper may list models, so --url must not send the saved token (or client secret) elsewhere."""
    standin.listed = UC
    if principal:
        assert setup("Databricks EU", SECRET, "--client-id", CLIENT_ID)[0] == 0
    else:
        assert setup()[0] == 0
    other = StandIn()
    try:
        other.listed = ["claude-opus-9"]
        monkeypatch.setattr("sys.stdin", io.StringIO(""))
        code, out, err = cli(
            "gateway", "Databricks EU", "--models", "--url", other.host, "--by", "agent:claude"
        )
        assert code == 2 and "Give the gateway's token" in out + err
        assert other.seen == []  # nothing was sent there at all
        # with a token of its own the other address is listed, but not kept as this gateway's list
        monkeypatch.setattr("sys.stdin", io.StringIO(TOKEN + "\n"))
        code, out, err = cli("gateway", "Databricks EU", "--models", "--url", other.host, "--token", "-")
        assert code == 0 and "claude-opus-9" in out, out + err
        assert _page(ws)["accounts"][0]["gateway"]["listed"] == UC
    finally:
        other.server.shutdown()
        other.server.server_close()
    # the saved address, typed again, still uses the saved sign-in
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    code, out, err = cli("gateway", "Databricks EU", "--models", "--url", standin.host)
    assert code == 0 and UC[0] in out, out + err


def test_the_page_saves_no_allowed_list_while_every_model_is_on():
    """ORCH-5540: the whole list saved as the allowed one refused every model the gateway added later."""
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    js = (Path(__file__).resolve().parents[1] / "src/orch_usage/web/usage.js").read_text(encoding="utf-8")
    start = js.index("  function allowedToSave(")
    body = js[start : js.index("  function modelsForm(", start)]
    code = (
        body
        + "console.log(JSON.stringify([['a','b'],['b']].map(on => allowedToSave(['a','b'], new Set(on)))))"
    )
    out = subprocess.run([node, "-e", code], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == [[], ["b"]]
    assert "allowed: allowedToSave(listed, allowed)}" in js


def test_the_page_shows_the_picked_models_and_saves_a_new_pick(setup, cli, ws, standin, monkeypatch):
    from orch import gateway as core

    standin.listed = UC
    setup()
    m = _page(ws)
    gw = m["accounts"][0]["gateway"]
    assert gw["listed"] == UC and gw["allowed"] == [] and gw["models"]["opus"] == "system.ai.claude-opus-5-5"
    assert gw["check"]["ok"] is True and "models" not in gw["check"]
    form = {
        "models": {
            "opus": "system.ai.claude-opus-5",
            "sonnet": "system.ai.claude-sonnet-4-6",
            "haiku": "system.ai.claude-haiku-4-5",
        },
        "allowed": ["system.ai.claude-opus-5", "system.ai.claude-sonnet-4-6", "system.ai.claude-haiku-4-5"],
    }
    code, out, err = _save(cli, monkeypatch, gw["item"], m["gateway_new"]["revision"], form)
    assert code == 0, out + err
    assert json.loads(out)["added"] is False and json.loads(out)["check"]["ok"] is True
    cfg = core.read(ws, store.load(ws)["accounts"][0]["gateway"]["keyname"])
    assert cfg["models"] == form["models"] and cfg["allowed"] == form["allowed"] and cfg["token"] == TOKEN
    gw = _page(ws)["accounts"][0]["gateway"]
    assert gw["models"] == form["models"] and gw["allowed"] == form["allowed"]
    assert TOKEN not in json.dumps(_page(ws))
    bad = {"models": {"opus": "system.ai.claude-opus-5-5"}, "allowed": ["system.ai.claude-opus-5"]}
    code, out, err = _save(cli, monkeypatch, gw["item"], m["gateway_new"]["revision"], bad)
    assert code == 2 and "not one of the allowed models" in out + err
    # every model on again (the page sends an empty list): one the gateway adds later is allowed too (ORCH-5540)
    later = "system.ai.claude-opus-9"
    standin.listed = [*UC, later]
    rev = _page(ws)["gateway_new"]["revision"]
    code, out, err = _save(cli, monkeypatch, gw["item"], rev, {"models": {"opus": later}, "allowed": []})
    assert code == 0, out + err
    cfg = core.read(ws, store.load(ws)["accounts"][0]["gateway"]["keyname"])
    assert cfg["allowed"] == [] and cfg["models"]["opus"] == later


def test_the_gateway_card_and_form_never_write_null():
    """A card without a limit wrote the word null: its parts are spread into append(), which writes null as text."""
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "src/orch_usage/web/usage.js").read_text(encoding="utf-8")
    part = js[js.index("function gatewayForm(") : js.index("function modelsLine(")]
    assert "].filter(Boolean)" in part
    # ORCH-83 draft C: the gateway is a tile drawn through h(), which drops null children; its models line and the
    # Models button (in Change rules) are only added when there is something to show
    assert "n.append(...kids.flat().filter(x => x != null && x !== false));" in js
    tile = js[js.index("  function tile(") : js.index("  function editRow(")]
    assert "const ml = modelsLine(g); if (ml) kids.push(ml);" in tile
    assert "formIn(modelsForm(model, a, formOut))}, 'Models')" in js
    assert "'Models'" in js and "data-model" in js and "allowed: allowedToSave(" in js


# ---- a service principal instead of a token (ALTY-59) -----------------------------------------------------


def test_a_service_principal_is_set_up_with_its_secret_on_stdin_and_signs_in_each_time(
    setup, cli, ws, standin
):
    from orch import gateway as core

    code, out, err = setup("Databricks SP", SECRET, "--client-id", CLIENT_ID)
    assert code == 0, err
    data = json.loads(out)
    assert data["added"] is True and data["check"]["ok"] is True
    cfg = core.read(ws, data["account"]["gateway"]["keyname"])
    assert cfg["token"] is None and (cfg["client_id"], cfg["client_secret"]) == (CLIENT_ID, SECRET)
    assert cfg["models"]["opus"] == "gw-opus-4-5"  # the model list was read with the signed-in token
    # it signed in for the model list and again for the check; the secret is never printed or kept by Usage
    assert [s[1] for s in standin.seen].count("/oidc/v1/token") == 2
    assert SECRET not in out + err and TOKEN not in out + err
    for p in store.usage_dir(ws).iterdir():
        if p.is_file():
            assert SECRET not in p.read_text(encoding="utf-8", errors="replace"), p

    # set again without a secret: the service principal is kept; the check signs in once more
    again = cli("gateway", "Databricks SP", "--haiku", "gw-haiku-4-5", "--json")
    assert again[0] == 0, again[2]
    assert core.read(ws, data["account"]["gateway"]["keyname"])["client_id"] == CLIENT_ID
    code, out, _ = cli("check", "--json")
    assert code == 0 and json.loads(out)["checks"][0]["ok"] is True


def test_a_wrong_client_secret_says_so_in_the_gateways_words(setup, ws, standin):
    code, out, err = setup("Databricks SP", "dose" + "0" * 32, "--client-id", CLIENT_ID)
    assert code == 2
    said = out + err
    assert "refused the service principal's sign-in (401): Client authentication failed" in said
    assert "client id and secret" in said and "dose" not in said
    assert not store.load(ws)["accounts"]


def test_a_token_replaces_a_service_principal_and_back(setup, cli, ws, standin):
    from orch import gateway as core

    code, out, err = setup("Databricks EU", SECRET, "--client-id", CLIENT_ID)
    assert code == 0, err
    name = json.loads(out)["account"]["gateway"]["keyname"]
    code, _, err = setup("Databricks EU", TOKEN)
    assert code == 0, err
    cfg = core.read(ws, name)
    assert cfg["token"] == TOKEN and "client_id" not in cfg
    code, _, err = setup("Databricks EU", SECRET, "--client-id", CLIENT_ID)
    assert code == 0, err
    assert core.read(ws, name)["client_id"] == CLIENT_ID


def test_with_no_gateway_set_up_usage_never_picks_one_and_the_page_shows_none(ws, no_switcher):
    """ORCH-3950: local only stays first class. A workspace with only the helper tool signed in on this computer
    starts on that tool's own sign-in: Usage names no gateway key, and its page lists no gateway account (adding
    one is an offer under Add an account, nothing more)."""
    from orch_usage import cli as usage_cli
    from orch_usage import page

    ask = {**req(ws), "agent": "claude", "agents": ["claude"]}
    ans = routing.decide(ws, ask)
    assert ans["go"] is True and "keyname" not in ans and "gateway" not in json.dumps(ans).lower()
    m = page.build(usage_cli.gather(ws), ws)
    assert not any(a.get("gateway") for a in m["accounts"])
    from orch import gateway as core

    assert core.keys(ws) == []


@pytest.mark.parametrize("more", [[], ["--models"]])
def test_a_wrong_address_is_refused_before_the_token_is_asked_for(cli, ws, monkeypatch, more):
    from orch_usage import cli as usage_cli

    monkeypatch.setattr(usage_cli, "_token", lambda args: pytest.fail("the token was asked for"))
    code, _out = cli("gateway", "Work", "--url", "http://gateway.example.com", *more)[:2]
    assert code == 2
