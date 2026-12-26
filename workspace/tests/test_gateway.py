"""A helper runs through a model gateway (ORCH-2795, gateway.py): the gateway's address, token and model
names live in the key store as one json key; a start on it hands them to the helper process only (the tool's
own gateway settings), its spend is counted from the tokens per model, and a check sends one tiny message.

Tested against a local stand-in that answers like the Databricks AI Gateway's Anthropic address
(POST <base>/v1/messages, `Authorization: Bearer <token>`)."""

import json
import os
import shlex
import stat
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from orch import config, gateway, keystart, keystore, runs, startask, tickets
from orch.errors import Refused

TOKEN = "dapi" + "0123456789abcdef" * 2 + "-3"  # the shape of a Databricks token; made up
MODELS = {"opus": "gw-claude-opus", "sonnet": "gw-claude-sonnet", "haiku": "gw-claude-haiku"}
HEADERS = {"x-databricks-use-coding-agent-mode": "true"}


class StandIn:
    """A stand-in gateway on this computer: knows one token and the models above; remembers each request."""

    def __init__(self):
        self.seen: list[dict] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                outer.seen.append(
                    {
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": body,
                    }
                )
                if self.headers.get("Authorization") != "Bearer " + TOKEN:
                    return self._send(401, {"error_code": "UNAUTHENTICATED", "message": "Invalid token"})
                if not self.path.endswith("/ai-gateway/anthropic/v1/messages"):
                    return self._send(404, {"error_code": "NOT_FOUND"})
                if body.get("model") not in MODELS.values():
                    return self._send(404, {"error_code": "RESOURCE_DOES_NOT_EXIST"})
                self._send(
                    200,
                    {
                        "id": "msg_standin",
                        "type": "message",
                        "role": "assistant",
                        "model": body["model"],
                        "content": [{"type": "text", "text": "p"}],
                        "usage": {"input_tokens": 1000, "output_tokens": 200},
                    },
                )

            def do_GET(self):
                if self.headers.get("Authorization") != "Bearer " + TOKEN:
                    return self._send(401, {"error_code": "UNAUTHENTICATED"})
                if self.path != "/api/2.0/serving-endpoints":
                    return self._send(404, {"error_code": "NOT_FOUND"})
                names = [
                    "gw-claude-sonnet-4",
                    "gw-claude-sonnet-4-5",
                    "gw-claude-haiku-4-5",
                    "gw-llama-3",
                    "bad name",
                ]
                self._send(200, {"endpoints": [{"name": n} for n in names]})

            def _send(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/ai-gateway/anthropic"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def standin():
    s = StandIn()
    yield s
    s.close()


def _cfg(url, token=TOKEN, models=MODELS):
    return gateway.parse(gateway.value(url, token, models, HEADERS))


# ---- the key ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://gw.example.test/ai-gateway/anthropic",  # http only to this computer
        "ftp://gw.example.test/x",
        "https://user:pw@gw.example.test/x",
        "https://gw.example.test/x?o=1",
        "",
    ],
)
def test_a_gateway_address_must_be_plain_https(url):
    with pytest.raises(Refused):
        gateway.check_url(url)


def test_the_key_needs_a_token_and_a_model_and_never_says_the_token():
    assert gateway.check_url("https://adb-1.2.azuredatabricks.net/ai-gateway/anthropic/")
    assert gateway.check_url("http://127.0.0.1:9/x") == "http://127.0.0.1:9/x"
    for bad in (
        {"url": "https://gw.example.test", "models": MODELS},
        {"url": "https://gw.example.test", "token": TOKEN, "models": {"other": "x"}},
        {"url": "https://gw.example.test", "token": TOKEN + "\n", "models": {}},
    ):
        with pytest.raises(Refused) as e:
            gateway.parse(json.dumps(bad))
        assert TOKEN not in str(e.value)
    cfg = gateway.parse(
        json.dumps(
            {
                "url": "https://gw.example.test/",
                "token": TOKEN,
                "models": {**MODELS, "fable": "x", "haiku": "bad name with spaces"},
                "headers": {"Authorization": "x", "x-ok": "1", "x-bad": "a\nb"},
            }
        )
    )
    assert cfg["url"] == "https://gw.example.test"
    assert set(cfg["models"]) == {"opus", "sonnet"}  # an unknown family and a bad name are left out
    assert cfg["headers"] == {"x-ok": "1"}  # never a second sign-in header


def test_the_token_shape_is_found_by_the_secret_scan():
    from orch import secretscan

    assert secretscan.find(f"token {TOKEN}")


# ---- the helper's environment ----------------------------------------------------------------------------


def test_claude_gets_the_gateway_as_its_own_settings_and_no_other_sign_in():
    from orch import adapters

    s = gateway.spec(adapters.load("claude"))
    assert s and s["url_env"] == "ANTHROPIC_BASE_URL" and s["token_env"] == "ANTHROPIC_AUTH_TOKEN"
    cfg = _cfg("https://gw.example.test/ai-gateway/anthropic")
    env = gateway.helper_env(
        s,
        cfg,
        {
            "PATH": "/bin",
            "ANTHROPIC_API_KEY": "inherited",
            "CLAUDE_CODE_OAUTH_TOKEN": "inherited",
            "ANTHROPIC_MODEL": "claude-other",
            "CLAUDE_CODE_USE_BEDROCK": "1",
            "ANTHROPIC_BASE_URL": "https://elsewhere.example.test",
        },
    )
    assert env["PATH"] == "/bin"
    assert env["ANTHROPIC_BASE_URL"] == "https://gw.example.test/ai-gateway/anthropic"
    assert env["ANTHROPIC_AUTH_TOKEN"] == TOKEN
    assert env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "gw-claude-opus"
    assert (
        env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "gw-claude-haiku"
    )  # subagents on haiku use the gateway's name
    assert env["ANTHROPIC_CUSTOM_HEADERS"] == "x-databricks-use-coding-agent-mode: true"
    for gone in (
        "ANTHROPIC_API_KEY",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "ANTHROPIC_MODEL",
        "CLAUDE_CODE_USE_BEDROCK",
    ):
        assert gone not in env
    assert [k for k, v in env.items() if TOKEN in v] == ["ANTHROPIC_AUTH_TOKEN"]


def test_a_tool_without_a_gateway_block_cannot_run_through_one():
    assert gateway.spec({"label": "x"}) is None
    assert gateway.spec({"gateway": {"url_env": "lower", "token_env": "T"}}) is None


# ---- spend -----------------------------------------------------------------------------------------------


def test_spend_counts_the_tokens_of_each_model_at_orchs_price_list():
    line = {
        "type": "result",
        "total_cost_usd": 99.0,  # the tool's own figure for names it does not know is not used
        "modelUsage": {
            "gw-claude-sonnet-4-5": {"inputTokens": 1_000_000, "outputTokens": 100_000},
            "gw-claude-haiku-4-5": {"inputTokens": 0, "outputTokens": 0, "cacheReadInputTokens": 1_000_000},
        },
    }
    got = gateway.turn_spend("noise\n" + json.dumps(line))
    assert got == {"usd": round(3.0 + 1.5 + 0.10, 6), "tokens": 2_100_000}  # sonnet-4 and haiku-4 rows


def test_spend_without_tokens_per_model_takes_the_tools_dollars_and_none_is_unknown():
    assert gateway.turn_spend(json.dumps({"type": "result", "total_cost_usd": 0.25}))["usd"] == 0.25
    assert gateway.turn_spend("no result line") == {"usd": None, "tokens": None}


# ---- does it work: the stand-in ---------------------------------------------------------------------


def test_the_check_sends_one_tiny_message_with_the_bearer_token(standin):
    r = gateway.check(_cfg(standin.base))
    assert r["ok"] is True and r["model"] == "haiku" and "gw-claude-haiku" in r["fact"]
    req = standin.seen[-1]
    assert req["path"] == "/ai-gateway/anthropic/v1/messages"
    assert req["headers"]["authorization"] == "Bearer " + TOKEN
    assert req["headers"]["x-databricks-use-coding-agent-mode"] == "true"
    assert req["body"]["max_tokens"] == 1 and req["body"]["model"] == "gw-claude-haiku"


@pytest.mark.parametrize(
    "change, word",
    [
        ({"token": "dapi" + "f" * 32}, "refused the token (401)"),
        ({"models": {"haiku": "not-there"}}, "does not know the address or the model not-there"),
    ],
)
def test_the_check_says_in_plain_words_what_is_wrong(standin, change, word):
    cfg = _cfg(standin.base, change.get("token", TOKEN), change.get("models", MODELS))
    r = gateway.check(cfg)
    assert r["ok"] is False and word in r["fact"] and r["next"]
    assert TOKEN not in json.dumps(r) and cfg["token"] not in json.dumps(r)


def test_the_check_of_a_gateway_that_is_not_there_says_so():
    s = StandIn()
    base = s.base
    s.close()
    r = gateway.check(_cfg(base), timeout=3)
    assert r["ok"] is False and "could not be reached" in r["fact"]


# ---- a helper start through the gateway (the run's wrapper, a fake tool that calls the stand-in) ----

FAKE = r"""
import json, os, sys, urllib.request
args = sys.argv[1:]
if args[:1] == ["--help"]:
    print("choices: auto"); sys.exit(0)
if args[:1] == ["--version"]:
    print("2.1.0 (Claude Code)"); sys.exit(0)
base, token = os.environ.get("ANTHROPIC_BASE_URL", ""), os.environ.get("ANTHROPIC_AUTH_TOKEN", "")
model = os.environ.get("ANTHROPIC_DEFAULT_SONNET_MODEL", "claude-sonnet")
req = urllib.request.Request(base + "/v1/messages", method="POST",
    data=json.dumps({"model": model, "max_tokens": 5,
                     "messages": [{"role": "user", "content": "x"}]}).encode())
req.add_header("Authorization", "Bearer " + token)
req.add_header("Content-Type", "application/json")
for line in filter(None, os.environ.get("ANTHROPIC_CUSTOM_HEADERS", "").splitlines()):
    k, v = line.split(": ", 1); req.add_header(k, v)
ans = json.loads(urllib.request.urlopen(req, timeout=10).read())
rep = {"base": base, "model": model, "args": args,
       "token_in": sorted(k for k, v in os.environ.items() if token and token in v),
       "inherited": [k for k in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR")
                     if k in os.environ]}
open(os.environ["FAKE_REPORT"], "a").write(json.dumps(rep) + "\n")
u = ans["usage"]
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok",
                  "total_cost_usd": 0,
                  "modelUsage": {ans["model"] + "-4-5": {"inputTokens": u["input_tokens"],
                                                        "outputTokens": u["output_tokens"]}}}))
"""


@pytest.fixture
def gw_ws(proj, run, subprocess_home, standin, tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("the fake helper is a shell stub")
    import shutil
    import tempfile

    d = tmp_path / "fakebin"
    d.mkdir()
    f = d / "claude"
    f.write_text(f"#!{sys.executable}\n" + FAKE)
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    report = tmp_path / "fake-report.jsonl"
    monkeypatch.setenv("PATH", str(d) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("FAKE_REPORT", str(report))
    monkeypatch.setenv("ORCH_CMD", f"{shlex.quote(sys.executable)} -m orch")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "inherited-value-that-must-not-reach-the-helper")
    for k in ("ORCH_RUN", "ORCH_TICKET"):
        monkeypatch.delenv(k, raising=False)
    root = Path(tempfile.mkdtemp(prefix="pytest-gateway-", dir=subprocess_home.parent))
    monkeypatch.chdir(root)
    keystore.add(root, "usage-gateway-abc123", "json", gateway.value(standin.base, TOKEN, MODELS, HEADERS))
    config.set_permissions(root, "ask")
    yield root, report
    shutil.rmtree(root, ignore_errors=True)


def _wrapping(tid):
    """Is the wrapper of this ticket's run still at work? One that ended and waits to be reaped is not."""
    ps = subprocess.run(["ps", "-axww", "-o", "stat=,command="], capture_output=True, text=True, check=True)
    return any("_wrap" in x and tid in x and not x.lstrip().startswith("Z") for x in ps.stdout.splitlines())


def _wait(root, tid, timeout=30):
    """The history once the run is over: its last line is written and its wrapper has ended. The wrapper
    writes the ticket index once more after that line: a look at every file could meet its temporary one."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if runs.read(root, tid) is None:
            hist = [h.get("text", "") for h in tickets.load(root, tid).get("history", [])]
            if any(
                h.startswith(("Spent ", "Spend on ", "The agent stopped", "The helper stopped")) for h in hist
            ) and not _wrapping(tid):
                return hist
        time.sleep(0.05)
    raise AssertionError(f"run on {tid} did not end")


def test_a_helper_runs_a_ticket_through_the_gateway_and_its_spend_is_counted(gw_ws, run, standin):
    root, report = gw_ws
    tid = json.loads(run("ticket", "new", "Sum the report", "--json", "--by", "human:t")[1])["id"]
    code, out, err = run(
        "run", "start", tid, "--agent", "claude", "--mode", "oneshot", "--json",
        "--credit-keyname", "usage-gateway-abc123", "--credit-account", "Databricks EU",
        "--credit-why", "helpers",
    )  # fmt: skip
    assert code == 0, err
    hist = _wait(root, tid)
    rep = json.loads(report.read_text().splitlines()[-1])
    assert rep["base"] == standin.base and rep["model"] == "gw-claude-sonnet"
    assert rep["token_in"] == ["ANTHROPIC_AUTH_TOKEN"]  # only the helper's own setting holds it
    assert rep["inherited"] == []  # no other sign-in reaches it
    assert TOKEN not in " ".join(rep["args"])
    assert standin.seen[-1]["headers"]["authorization"] == "Bearer " + TOKEN
    assert "Runs on Databricks EU: helpers." in hist
    usd = (1000 * 3.0 + 200 * 15.0) / 1_000_000  # sonnet-4 row of orch's price list
    assert f"Spent {keystart.money(usd)} dollars on Databricks EU." in hist
    rows = [json.loads(x) for x in (root / ".orch/run" / keystart.SPEND_LOG).read_text().splitlines()]
    assert rows[-1]["account"] == "Databricks EU" and rows[-1]["usd"] == round(usd, 6)
    assert json.loads(out)["mode"] == "oneshot"
    for d, _, files in os.walk(root):
        for name in files:
            p = Path(d) / name
            assert TOKEN.encode() not in p.read_bytes(), f"the token is in {p}"


def test_a_key_that_is_not_a_gateway_cannot_run_one(gw_ws, run):
    root, _ = gw_ws
    keystore.add(root, "notes", "json", json.dumps({"a": 1}))
    tid = json.loads(run("ticket", "new", "x", "--json", "--by", "human:t")[1])["id"]
    code, _, _ = run(
        "run", "start", tid, "--agent", "claude", "--mode", "oneshot",
        "--credit-keyname", "notes", "--credit-account", "Notes",
    )  # fmt: skip
    assert code == 0  # the start is accepted; the wrapper refuses the key before the helper runs
    deadline = time.monotonic() + 30
    while runs.read(root, tid) is not None and time.monotonic() < deadline:
        time.sleep(0.05)
    hist = " ".join(h.get("text", "") for h in tickets.load(root, tid).get("history", []))
    assert "could not hand the API key to the helper: The gateway address is missing" in hist


# ---- Usage picks it: the before-start answer names the key -------------------------------------------------


def test_an_answer_with_a_keyname_is_passed_on_with_its_account(monkeypatch, proj):
    tid = tickets.create(proj, "x", "human:t")["id"]
    monkeypatch.setattr(startask, "askers", lambda root: {"usage": {"run": "x"}})
    ans = {"go": True, "account": "Databricks EU", "keyname": "usage-gateway-abc123", "say": "Runs on it."}
    monkeypatch.setattr(startask, "_ask", lambda *a: ans)
    out, notes = startask.ask(proj, tid, "agent:automation", None, "claude", False)
    assert (
        out["key"] == "usage-gateway-abc123"
        and out["account"] == "Databricks EU"
        and out["why"] == "Runs on it."
    )
    monkeypatch.setattr(startask, "_ask", lambda *a: {**ans, "keyname": "../../etc"})
    assert "key" not in startask.ask(proj, tid, "agent:automation", None, "claude", False)[0]


def test_a_picked_gateway_start_runs_through_it_even_from_inside_a_helper(gw_ws, run, monkeypatch):
    """A helper starting a sub-ticket: Usage picked the gateway (not the caller), so the start runs on it."""
    root, report = gw_ws
    tid = tickets.create(root, "Sub task", "human:t")["id"]
    monkeypatch.setattr(startask, "askers", lambda r: {"usage": {"run": "x"}})
    monkeypatch.setattr(
        startask,
        "_ask",
        lambda *a: {
            "go": True,
            "account": "Databricks EU",
            "keyname": "usage-gateway-abc123",
            "say": "Runs on it.",
        },
    )
    monkeypatch.setenv("ORCH_TICKET", "t_parent")  # as inside a helper
    rec = runs.start(root, tid, "agent:claude", agent="claude", mode="oneshot")
    assert rec["mode"] == "oneshot"  # a gateway may also run live (test_gateway_live.py); here one step
    monkeypatch.delenv("ORCH_TICKET")
    hist = _wait(root, tid)
    assert "Runs on Databricks EU: Runs on it." in hist


def test_a_picked_key_that_is_not_here_starts_as_usual_with_a_note(gw_ws, monkeypatch):
    root, _ = gw_ws
    tid = tickets.create(root, "Sub task", "human:t")["id"]
    monkeypatch.setattr(startask, "askers", lambda r: {"usage": {"run": "x"}})
    monkeypatch.setattr(
        startask,
        "_ask",
        lambda *a: {"go": True, "account": "Databricks EU", "keyname": "usage-gateway-zzzzzz"},
    )
    picked: dict = {}
    notes: list = []
    runs._ask_addons(root, tid, "agent:automation", "oneshot", "claude", False, notes, False, picked)
    assert picked == {"account": "Databricks EU", "key": "usage-gateway-zzzzzz", "why": "", "by": "usage"}
    with pytest.raises(Refused, match="no key named"):
        keystart.check(root, "claude", picked, picked=True)


def test_the_model_names_are_the_newest_the_workspace_lists(standin):
    got = gateway.models(standin.base, TOKEN)
    assert got == {"sonnet": "gw-claude-sonnet-4-5", "haiku": "gw-claude-haiku-4-5"}  # no opus listed
    assert gateway.models(standin.base, "dapi" + "e" * 32) == {}  # a refused token: none known


def test_the_tools_that_can_run_through_a_gateway_come_from_their_adapters():
    from orch import adapters

    names = gateway.tools()
    assert names and all(gateway.spec(adapters.load(n)) for n in names)


def test_doctor_shows_whether_each_gateway_answers(gw_ws, standin):
    from orch import cli_leave

    root, _ = gw_ws
    rows = [r for r in cli_leave.doctor(root)["checks"] if r["name"].startswith("gateway ")]
    assert [r["ok"] for r in rows] == [True] and "answers with gw-claude-haiku" in rows[0]["fact"]
    standin.close()
    rows = [r for r in cli_leave.doctor(root)["checks"] if r["name"].startswith("gateway ")]
    assert rows[0]["ok"] is False and "could not be reached" in rows[0]["fact"] and rows[0]["next"]
    assert TOKEN not in json.dumps(rows)


# ---- ALTY-59: the model list, the gateway's own reason, allowed models (fake opener, no network) ----------

UC = [
    "system.ai.claude-haiku-4-5",
    "system.ai.claude-haiku-5-5",
    "system.ai.claude-opus-4-8",
    "system.ai.claude-opus-5",
    "system.ai.claude-opus-5-5",
    "system.ai.claude-sonnet-4-6",
    "system.ai.claude-sonnet-5-5",
]


class _Answer:
    def __init__(self, obj, status=200):
        self.body, self.status = json.dumps(obj).encode(), status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return self.body


def _opener(routes: dict, seen: list):
    """A fake urlopen: path -> json answer, or (code, json) for a refusal; remembers each request."""
    import io
    import urllib.error
    import urllib.parse

    def open_(req, timeout=None):
        path = urllib.parse.urlsplit(req.full_url).path
        seen.append({"path": path, "headers": {k.lower(): v for k, v in req.header_items()}})
        got = routes.get(path)
        if got is None:
            raise urllib.error.HTTPError(
                req.full_url, 404, "x", {}, io.BytesIO(b'{"error_code":"NOT_FOUND"}')
            )
        if isinstance(got, tuple):
            raise urllib.error.HTTPError(
                req.full_url, got[0], "x", {}, io.BytesIO(json.dumps(got[1]).encode())
            )
        return _Answer(got)

    return open_


BASE = "https://adb-1.2.azuredatabricks.net/ai-gateway/anthropic"


def test_the_models_come_from_the_gateways_anthropic_list_first():
    seen: list = []
    listed = {"data": [{"type": "model", "id": n, "display_name": n} for n in UC] + [{"id": "bad name"}]}
    op = _opener({"/ai-gateway/anthropic/v1/models": listed}, seen)
    assert gateway.list_models(BASE, TOKEN, HEADERS, opener=op) == UC
    assert seen[0]["headers"]["authorization"] == "Bearer " + TOKEN
    assert seen[0]["headers"]["anthropic-version"] == "2023-06-01"
    assert seen[0]["headers"]["x-databricks-use-coding-agent-mode"] == "true"
    assert len(seen) == 1  # the endpoint list is not asked when this one answers
    assert gateway.models(BASE, TOKEN, opener=op) == {
        "opus": "system.ai.claude-opus-5-5",
        "sonnet": "system.ai.claude-sonnet-5-5",
        "haiku": "system.ai.claude-haiku-5-5",
    }


def test_without_the_anthropic_list_the_serving_endpoints_are_read():
    seen: list = []
    op = _opener(
        {"/api/2.0/serving-endpoints": {"endpoints": [{"name": "databricks-claude-opus-4-5"}]}}, seen
    )
    assert gateway.list_models(BASE, TOKEN, opener=op) == ["databricks-claude-opus-4-5"]
    assert [s["path"] for s in seen] == ["/ai-gateway/anthropic/v1/models", "/api/2.0/serving-endpoints"]
    assert gateway.list_models(BASE, TOKEN, opener=_opener({}, [])) == []


def _refused(code, body):
    return _opener({"/ai-gateway/anthropic/v1/messages": (code, body)}, [])


def test_the_check_shows_the_gateways_own_reason_for_a_refused_model():
    cfg = _cfg(BASE, models={"haiku": "databricks-claude-haiku-4-5"})
    msg = "'databricks-claude-haiku-4-5' is no longer available. Use Unity Catalog model services."
    r = gateway.check(cfg, opener=_refused(403, {"error_code": "PERMISSION_DENIED", "message": msg}))
    assert r["ok"] is False and r["status"] == 403
    assert "refused the model databricks-claude-haiku-4-5 (403)" in r["fact"]
    assert "no longer available. Use Unity Catalog model services" in r["fact"]
    assert "token" not in r["next"].lower()  # not a token problem: no new token asked for
    r = gateway.check(
        cfg, opener=_refused(404, {"error_code": "NOT_FOUND", "message": "'x' does not exist."})
    )
    assert "does not know the address or the model" in r["fact"] and "'x' does not exist" in r["fact"]


def test_a_refused_token_still_asks_for_a_new_one_and_never_shows_a_token():
    cfg = _cfg(BASE)
    body = {
        "error": {
            "type": "authentication_error",
            "message": f"Invalid access token {TOKEN} for dapi{'a' * 20}",
        }
    }
    for code in (401, 403):
        r = gateway.check(cfg, opener=_refused(code, body))
        assert f"refused the token ({code})" in r["fact"] and "new token" in r["next"]
        assert TOKEN not in json.dumps(r) and "dapi" not in json.dumps(r)
    r = gateway.check(cfg, opener=_refused(403, {}))  # no reason given: as before
    assert "refused the token (403)." in r["fact"]
    r = gateway.check(cfg, opener=_refused(400, {"message": "too long " * 80}))
    why = r["fact"].split(": ", 1)[1]
    assert len(why) <= gateway.REASON_MAX + 10 and "..." in why


def test_allowed_models_are_kept_and_a_pick_outside_them_is_refused():
    allowed = ["system.ai.claude-opus-5-5", "system.ai.claude-haiku-5-5"]
    picks = {"opus": "system.ai.claude-opus-5-5", "haiku": "system.ai.claude-haiku-5-5"}
    cfg = gateway.parse(gateway.value(BASE, TOKEN, picks, HEADERS, allowed))
    assert cfg["allowed"] == allowed and cfg["models"] == picks
    with pytest.raises(Refused, match="not one of its allowed models"):
        gateway.value(BASE, TOKEN, {**picks, "sonnet": "system.ai.claude-sonnet-5-5"}, HEADERS, allowed)
    assert gateway.parse(gateway.value(BASE, TOKEN, picks))["allowed"] == []  # none kept: every model


# ---- a service principal signs in with OAuth (ALTY-59) ---------------------------------------------------

CLIENT = ("4f1c0e2a-1111-2222-3333-444455556666", "dose" + "a1b2c3d4" * 4)  # made up
FRESH = "eyJ" + "fresh0token" * 4  # made up


def _sp_opener(routes: dict, seen: list):
    """_opener that also remembers each request's method and body (the OAuth sign-in is a form POST)."""
    inner = _opener(routes, seen)

    def open_(req, timeout=None):
        try:
            return inner(req, timeout)
        finally:
            seen[-1].update(method=req.get_method(), body=(req.data or b"").decode())

    return open_


def _sp_cfg(models=MODELS):
    return gateway.parse(gateway.value(BASE, None, models, HEADERS, client=CLIENT))


def test_the_key_can_hold_a_service_principal_instead_of_a_token():
    cfg = _sp_cfg()
    assert cfg["token"] is None and (cfg["client_id"], cfg["client_secret"]) == CLIENT
    assert "token" not in json.loads(gateway.value(BASE, None, MODELS, client=CLIENT))
    assert gateway.is_gateway(gateway.value(BASE, None, MODELS, client=CLIENT))
    with pytest.raises(Refused, match="no usable token"):  # a client id alone is not enough
        gateway.parse(json.dumps({"url": BASE, "client_id": CLIENT[0], "models": MODELS}))
    assert "client_id" not in _cfg(BASE)  # a token key stays as it was


def test_a_service_principal_signs_in_with_client_credentials_before_each_use():
    import base64
    import urllib.parse

    seen: list = []
    op = _sp_opener(
        {
            "/oidc/v1/token": {"access_token": FRESH, "token_type": "Bearer", "expires_in": 3600},
            "/ai-gateway/anthropic/v1/messages": {"type": "message"},
        },
        seen,
    )
    cfg = gateway.signed_in(_sp_cfg(), opener=op)
    assert cfg["token"] == FRESH
    sign_in = seen[0]
    assert sign_in["path"] == "/oidc/v1/token" and sign_in["method"] == "POST"
    assert urllib.parse.parse_qs(sign_in["body"]) == {
        "grant_type": ["client_credentials"],
        "scope": ["all-apis"],
    }
    basic = base64.b64encode(f"{CLIENT[0]}:{CLIENT[1]}".encode()).decode()
    assert sign_in["headers"]["authorization"] == "Basic " + basic
    assert gateway.signed_in(_cfg(BASE), opener=op)["token"] == TOKEN  # a token key: no sign-in
    assert len(seen) == 1

    seen.clear()
    r = gateway.check(_sp_cfg(), opener=op)  # the check signs in, then sends the message with the fresh token
    assert r["ok"] is True
    assert [s["path"] for s in seen] == ["/oidc/v1/token", "/ai-gateway/anthropic/v1/messages"]
    assert seen[1]["headers"]["authorization"] == "Bearer " + FRESH


def test_the_helper_gets_the_fresh_token_never_the_client_secret():
    from orch import adapters

    s = gateway.spec(adapters.load("claude"))
    op = _sp_opener({"/oidc/v1/token": {"access_token": FRESH}}, [])
    env = gateway.helper_env(s, gateway.signed_in(_sp_cfg(), opener=op), {"PATH": "/bin"})
    assert env["ANTHROPIC_AUTH_TOKEN"] == FRESH
    assert not [k for k, v in env.items() if CLIENT[1] in v or CLIENT[0] in v]


def test_a_refused_sign_in_says_what_to_do_and_never_shows_the_secret():
    body = {"error": "invalid_client", "error_description": f"Client authentication failed for {CLIENT[1]}"}
    op = _sp_opener({"/oidc/v1/token": (401, body)}, [])
    r = gateway.check(_sp_cfg(), opener=op)
    assert r["ok"] is False and r["status"] is None
    assert "refused the service principal's sign-in (401): Client authentication failed" in r["fact"]
    assert "client id and secret" in r["next"]
    assert CLIENT[1] not in json.dumps(r)
    with pytest.raises(Refused, match="refused the service principal's sign-in") as e:
        gateway.signed_in(_sp_cfg(), opener=op)
    assert CLIENT[1] not in str(e.value)
    r = gateway.check(_sp_cfg(), opener=_sp_opener({"/oidc/v1/token": {"token_type": "Bearer"}}, []))
    assert "answered the sign-in without a token" in r["fact"]
