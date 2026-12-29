# ruff: noqa: E501
"""Gateway kinds (ORCH-3949, gateway.py KINDS): an Anthropic-style address, the Databricks AI Gateway,
Microsoft Foundry and an OpenAI-style address. Each kind hands the helper its own settings and nothing else;
a helper runs a ticket through each kind against a fake gateway on this computer; health() says whether a
gateway answers and takes the key before a start, without spending tokens."""

import json
import os
import shlex
import stat
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from orch import adapters, config, gateway, keystart, keystore, launchenv, runs, tickets
from orch.errors import Refused

TOKEN = "gwk-" + "0123456789abcdef" * 2  # made up
MODELS = {"opus": "gw-claude-opus", "sonnet": "gw-claude-sonnet", "haiku": "gw-claude-haiku"}
OPENAI_MODELS = ["gw-gpt-a", "gw-gpt-b"]


class FakeGateway:
    """One fake gateway that speaks every kind at its own path:
    /anthropic-style/v1/...   Bearer token (anthropic, databricks)
    /foundry/anthropic/v1/... x-api-key (Microsoft Foundry); no model list (404)
    /openai/v1/...            Bearer token, /chat/completions and /models
    `mode`: ok | down (500) | busy (429)."""

    def __init__(self):
        self.seen: list[dict] = []
        self.mode = "ok"
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _authed(self):
                if self.path.startswith("/foundry/"):
                    return self.headers.get("x-api-key") == TOKEN
                return self.headers.get("Authorization") == "Bearer " + TOKEN

            def _allowed(self):
                outer.seen.append(
                    {
                        "method": self.command,
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                    }
                )
                if outer.mode == "down":
                    self._send(500, {"error": {"message": "upstream down"}})
                    return False
                if outer.mode == "busy":
                    self._send(429, {"error": {"message": "slow down"}})
                    return False
                if not self._authed():
                    self._send(401, {"error": {"message": "bad key"}})
                    return False
                return True

            def do_GET(self):
                if not self._allowed():
                    return
                if self.path == "/anthropic-style/v1/models":
                    return self._send(200, {"data": [{"id": m} for m in MODELS.values()]})
                if self.path == "/openai/v1/models":
                    return self._send(200, {"object": "list", "data": [{"id": m} for m in OPENAI_MODELS]})
                self._send(404, {"error": {"message": "no such path"}})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                if not self._allowed():
                    return
                outer.seen[-1]["body"] = body
                if self.path in ("/anthropic-style/v1/messages", "/foundry/anthropic/v1/messages"):
                    return self._send(
                        200,
                        {
                            "type": "message",
                            "model": body.get("model"),
                            "content": [{"type": "text", "text": "p"}],
                            "usage": {"input_tokens": 1000, "output_tokens": 200},
                        },
                    )
                if self.path == "/openai/v1/chat/completions":
                    return self._send(
                        200,
                        {
                            "object": "chat.completion",
                            "model": body.get("model"),
                            "choices": [{"index": 0, "message": {"role": "assistant", "content": "p"}}],
                            "usage": {"prompt_tokens": 1000, "completion_tokens": 200},
                        },
                    )
                self._send(404, {"error": {"message": "no such path"}})

            def _send(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.host = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def url(self, kind: str) -> str:
        return (
            self.host
            + {
                "anthropic": "/anthropic-style",
                "databricks": "/anthropic-style",
                "foundry": "/foundry/anthropic",
                "openai": "/openai/v1",
            }[kind]
        )

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def fake():
    f = FakeGateway()
    yield f
    f.close()


def _cfg(fake, kind, token=TOKEN):
    models = {} if kind == "openai" else MODELS
    return gateway.parse(gateway.value(fake.url(kind), token, models, kind=kind))


# ---- the key ---------------------------------------------------------------------------------------------


def test_a_key_without_a_kind_is_an_anthropic_style_gateway_as_before():
    old = json.dumps({"url": "https://gw.example.test", "token": TOKEN, "models": MODELS})
    assert gateway.parse(old)["kind"] == "anthropic"
    assert "kind" not in json.loads(gateway.value("https://gw.example.test", TOKEN, MODELS))


def test_an_unknown_kind_is_refused_and_an_openai_key_needs_no_claude_models():
    with pytest.raises(Refused) as e:
        gateway.parse(
            json.dumps({"kind": "bedrock", "url": "https://x.test", "token": TOKEN, "models": MODELS})
        )
    assert "unknown kind" in str(e.value) and TOKEN not in str(e.value)
    cfg = gateway.parse(gateway.value("https://gw.example.test/v1", TOKEN, {}, kind="openai"))
    assert cfg["kind"] == "openai" and cfg["models"] == {}
    with pytest.raises(Refused):  # an Anthropic style still needs its model names
        gateway.value("https://gw.example.test", TOKEN, {}, kind="foundry")


def test_the_https_rule_holds_for_every_kind():
    for kind in gateway.KINDS:
        with pytest.raises(Refused):
            gateway.value("http://gw.example.test/v1", TOKEN, MODELS, kind=kind)


# ---- each kind's settings for the helper ---------------------------------------------------------------

STRAY = {
    "PATH": "/bin",
    "ANTHROPIC_API_KEY": "inherited",
    "ANTHROPIC_AUTH_TOKEN": "inherited",
    "ANTHROPIC_BASE_URL": "https://elsewhere.example.test",
    "ANTHROPIC_CUSTOM_HEADERS": "x-other: 1",
    "CLAUDE_CODE_OAUTH_TOKEN": "inherited",
    "CLAUDE_CODE_USE_BEDROCK": "1",
    "CLAUDE_CODE_USE_FOUNDRY": "yes",
    "ANTHROPIC_FOUNDRY_RESOURCE": "other-resource",
    "ANTHROPIC_FOUNDRY_API_KEY": "inherited",
    "CODEX_API_KEY": "inherited",
    "OPENAI_API_KEY": "inherited",
    "OPENAI_BASE_URL": "https://elsewhere.example.test/v1",
}


def _env(tool, kind):
    cfg = gateway.parse(
        gateway.value(
            {"openai": "https://gw.example.test/v1"}.get(kind, "https://gw.example.test/x"),
            TOKEN,
            {} if kind == "openai" else MODELS,
            {"x-databricks-use-coding-agent-mode": "true"} if kind == "databricks" else None,
            kind=kind,
        )
    )
    s = gateway.spec(adapters.load(tool), gateway.STYLE[kind])
    assert s, f"{tool} has no {kind} style"
    env = gateway.helper_env(s, cfg, STRAY)
    handed = env.pop(launchenv.HANDED).split(",")  # ORCH-5165: the names it set, for a start made from inside
    assert {s["url_env"], s["token_env"]} <= set(handed) and TOKEN not in ",".join(handed)
    assert [k for k, v in env.items() if TOKEN in v] == [s["token_env"]]  # only its own setting holds it
    return {k: v for k, v in env.items() if k != "PATH" and v != STRAY.get(k)}


@pytest.mark.parametrize("kind", ["anthropic", "databricks"])
def test_an_anthropic_style_gateway_sets_the_base_address_and_bearer_token_only(kind):
    env = _env("claude", kind)
    assert env.pop("ANTHROPIC_BASE_URL") == "https://gw.example.test/x"
    assert env.pop("ANTHROPIC_AUTH_TOKEN") == TOKEN
    assert env.pop("ANTHROPIC_DEFAULT_OPUS_MODEL") == "gw-claude-opus"
    env.pop("ANTHROPIC_DEFAULT_SONNET_MODEL"), env.pop("ANTHROPIC_DEFAULT_HAIKU_MODEL")
    if kind == "databricks":
        assert env.pop("ANTHROPIC_CUSTOM_HEADERS") == "x-databricks-use-coding-agent-mode: true"
    assert env == {"CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "0", "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1"}
    full = gateway.helper_env(gateway.spec(adapters.load("claude")), _cfg_plain(kind), STRAY)
    for gone in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_FOUNDRY",
                 "ANTHROPIC_FOUNDRY_RESOURCE", "ANTHROPIC_FOUNDRY_API_KEY"):  # fmt: skip
        assert gone not in full


def _cfg_plain(kind):
    return gateway.parse(gateway.value("https://gw.example.test/x", TOKEN, MODELS, kind=kind))


def test_a_foundry_gateway_uses_the_tools_own_foundry_switch_and_no_anthropic_address():
    env = _env("claude", "foundry")
    assert env == {
        "CLAUDE_CODE_USE_FOUNDRY": "1",
        "ANTHROPIC_FOUNDRY_BASE_URL": "https://gw.example.test/x",
        "ANTHROPIC_FOUNDRY_API_KEY": TOKEN,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": "gw-claude-opus",  # Foundry's deployment names
        "ANTHROPIC_DEFAULT_SONNET_MODEL": "gw-claude-sonnet",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": "gw-claude-haiku",
        "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "0",
        "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1",
    }
    full = gateway.helper_env(gateway.spec(adapters.load("claude"), "foundry"), _cfg_plain("foundry"), STRAY)
    for gone in ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_CUSTOM_HEADERS",
                 "ANTHROPIC_FOUNDRY_RESOURCE", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_OAUTH_TOKEN"):  # fmt: skip
        assert gone not in full


def test_an_openai_style_gateway_goes_to_a_tool_that_speaks_it():
    env = _env("codex", "openai")
    # CODEX_API_KEY is the key `codex exec` takes over a sign-in stored in ~/.codex/auth.json; OPENAI_API_KEY is
    # skipped when a sign-in is stored, so the person's own OpenAI or ChatGPT sign-in would go to the gateway host.
    assert env == {"OPENAI_BASE_URL": "https://gw.example.test/v1", "CODEX_API_KEY": TOKEN}
    full = gateway.helper_env(gateway.spec(adapters.load("codex"), "openai"), _cfg_plain("openai"), STRAY)
    assert "OPENAI_API_KEY" not in full and full["CODEX_API_KEY"] == TOKEN
    assert gateway.spec(adapters.load("claude"), "openai") is None
    assert gateway.spec(adapters.load("codex"), "anthropic") is None
    assert gateway.tools(kind="openai") == ["codex"]
    assert gateway.tools(kind="foundry") == ["claude"] and gateway.tools() == ["claude"]


def test_a_flat_gateway_block_is_the_anthropic_style():
    flat = {"gateway": {"url_env": "BASE", "token_env": "TOK"}}
    assert gateway.spec(flat)["url_env"] == "BASE"
    assert gateway.spec(flat, "openai") is None


# ---- the check and the health check ----------------------------------------------------------------------


@pytest.mark.parametrize("kind", gateway.KINDS)
def test_the_check_speaks_each_kinds_own_api(fake, kind):
    r = gateway.check(_cfg(fake, kind), timeout=5)
    assert r["ok"] is True, r
    last = fake.seen[-1]
    if kind == "openai":
        assert last["path"] == "/openai/v1/chat/completions" and last["body"]["model"] == "gw-gpt-a"
    elif kind == "foundry":
        assert last["path"] == "/foundry/anthropic/v1/messages" and last["headers"]["x-api-key"] == TOKEN
        assert "authorization" not in last["headers"]
    else:
        assert last["path"] == "/anthropic-style/v1/messages"
        assert last["headers"]["authorization"] == "Bearer " + TOKEN


def test_an_anthropic_answer_from_an_openai_address_is_not_taken():
    cfg = gateway.parse(gateway.value("https://gw.example.test/v1", TOKEN, {"sonnet": "m"}, kind="openai"))

    class A:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=-1):
            return json.dumps({"type": "message"}).encode()

    r = gateway.check(cfg, opener=lambda req, timeout: A())
    assert r["ok"] is False and "OpenAI-style" in r["fact"]


@pytest.mark.parametrize("kind", gateway.KINDS)
def test_health_needs_no_message_and_says_ok(fake, kind):
    r = gateway.health(_cfg(fake, kind))
    assert r == {"ok": True, "state": "ok", "fact": "127.0.0.1 answers."}
    assert all(s["method"] == "GET" for s in fake.seen)  # nothing spent


@pytest.mark.parametrize(("mode", "state"), [("down", "down"), ("busy", "busy")])
def test_health_says_when_a_gateway_is_down_or_busy(fake, mode, state):
    fake.mode = mode
    r = gateway.health(_cfg(fake, "anthropic"))
    assert r["ok"] is False and r["state"] == state


def test_health_says_when_the_key_is_refused_and_never_shows_it(fake):
    r = gateway.health(_cfg(fake, "openai", token="gwk-wrong-" + "x" * 20))
    assert r["ok"] is False and r["state"] == "key" and "gwk-" not in r["fact"]


def test_health_of_a_gateway_that_is_not_there(fake):
    url = fake.url("anthropic")
    fake.close()
    r = gateway.health(gateway.parse(gateway.value(url, TOKEN, MODELS)), timeout=2)
    assert r["ok"] is False and r["state"] == "down"


# ---- a helper runs a ticket through each kind -------------------------------------------------------------

FAKE_CLAUDE = r"""
import json, os, sys, urllib.request
args = sys.argv[1:]
if args[:1] == ["--help"]:
    print("choices: auto"); sys.exit(0)
if args[:1] == ["--version"]:
    print("2.1.0 (Claude Code)"); sys.exit(0)
if os.environ.get("CLAUDE_CODE_USE_FOUNDRY") == "1":
    base, token = os.environ["ANTHROPIC_FOUNDRY_BASE_URL"], os.environ["ANTHROPIC_FOUNDRY_API_KEY"]
    auth = ("x-api-key", token)
else:
    base, token = os.environ["ANTHROPIC_BASE_URL"], os.environ["ANTHROPIC_AUTH_TOKEN"]
    auth = ("Authorization", "Bearer " + token)
model = os.environ.get("ANTHROPIC_DEFAULT_SONNET_MODEL", "claude-sonnet")
req = urllib.request.Request(base + "/v1/messages", method="POST",
    data=json.dumps({"model": model, "max_tokens": 5, "messages": [{"role": "user", "content": "x"}]}).encode())
req.add_header(*auth)
req.add_header("Content-Type", "application/json")
for line in filter(None, os.environ.get("ANTHROPIC_CUSTOM_HEADERS", "").splitlines()):
    k, v = line.split(": ", 1); req.add_header(k, v)
ans = json.loads(urllib.request.urlopen(req, timeout=10).read())
open(os.environ["FAKE_REPORT"], "a").write(json.dumps({"tool": "claude", "base": base, "model": model,
    "token_in": sorted(k for k, v in os.environ.items() if token in v)}) + "\n")
u = ans["usage"]
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok", "total_cost_usd": 0,
    "modelUsage": {ans["model"] + "-4-5": {"inputTokens": u["input_tokens"], "outputTokens": u["output_tokens"]}}}))
"""

FAKE_CODEX = r"""
import json, os, sys, urllib.request
args = sys.argv[1:]
if args[:1] in (["--help"], ["--version"]):
    print("codex-cli 0.50.0"); sys.exit(0)
assert "OPENAI_API_KEY" not in os.environ  # a gateway start uses Codex's exec key, never a stored sign-in
base, token = os.environ["OPENAI_BASE_URL"], os.environ["CODEX_API_KEY"]
req = urllib.request.Request(base + "/chat/completions", method="POST",
    data=json.dumps({"model": "gw-gpt-a", "messages": [{"role": "user", "content": "x"}]}).encode())
req.add_header("Authorization", "Bearer " + token)
req.add_header("Content-Type", "application/json")
ans = json.loads(urllib.request.urlopen(req, timeout=10).read())
open(os.environ["FAKE_REPORT"], "a").write(json.dumps({"tool": "codex", "base": base,
    "token_in": sorted(k for k, v in os.environ.items() if token in v)}) + "\n")
print(json.dumps({"type": "thread.started", "thread_id": "th_1"}))
u = ans["usage"]
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": u["prompt_tokens"], "output_tokens": u["completion_tokens"]}}))
"""


@pytest.fixture
def kinds_ws(proj, run, subprocess_home, fake, tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("the fake helpers are script stubs")
    import shutil
    import tempfile

    d = tmp_path / "fakebin"
    d.mkdir()
    for name, body in (("claude", FAKE_CLAUDE), ("codex", FAKE_CODEX)):
        f = d / name
        f.write_text(f"#!{sys.executable}\n" + body)
        f.chmod(f.stat().st_mode | stat.S_IEXEC)
    report = tmp_path / "fake-report.jsonl"
    monkeypatch.setenv("PATH", str(d) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("FAKE_REPORT", str(report))
    monkeypatch.setenv("ORCH_CMD", f"{shlex.quote(sys.executable)} -m orch")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "inherited-value-that-must-not-reach-the-helper")
    monkeypatch.setenv("OPENAI_API_KEY", "inherited-value-that-must-not-reach-the-helper")
    for k in ("ORCH_RUN", "ORCH_TICKET"):
        monkeypatch.delenv(k, raising=False)
    root = Path(tempfile.mkdtemp(prefix="pytest-gwkinds-", dir=subprocess_home.parent))
    monkeypatch.chdir(root)
    for kind in gateway.KINDS:
        models = {} if kind == "openai" else MODELS
        keystore.add(
            root, f"usage-gateway-{kind}", "json", gateway.value(fake.url(kind), TOKEN, models, kind=kind)
        )
    config.set_permissions(root, "ask")
    yield root, report
    shutil.rmtree(root, ignore_errors=True)


def _wait(root, tid, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if runs.read(root, tid) is None:
            hist = [h.get("text", "") for h in tickets.load(root, tid).get("history", [])]
            if any(
                h.startswith(("Spent ", "Spend on ", "The agent stopped", "The helper stopped")) for h in hist
            ):
                return hist
        time.sleep(0.05)
    raise AssertionError(f"run on {tid} did not end")


@pytest.mark.parametrize(
    ("kind", "tool"),
    [("anthropic", "claude"), ("databricks", "claude"), ("foundry", "claude"), ("openai", "codex")],
)
def test_a_helper_runs_a_ticket_through_each_gateway_kind(kinds_ws, run, fake, kind, tool):
    root, report = kinds_ws
    code, out, err = run("ticket", "new", f"Work through the {kind} gateway", "--json", "--by", "human:t")
    assert code == 0, err
    tid = json.loads(out)["id"]
    code, out, err = run(
        "run", "start", tid, "--agent", tool, "--mode", "oneshot", "--json",
        "--credit-keyname", f"usage-gateway-{kind}", "--credit-account", f"GW {kind}",
        "--credit-why", "helpers",
    )  # fmt: skip
    assert code == 0, err
    hist = _wait(root, tid)
    rep = json.loads(report.read_text().splitlines()[-1])
    assert rep["tool"] == tool and rep["base"] == fake.url(kind)
    assert len(rep["token_in"]) == 1  # only the tool's own setting holds the key
    posts = [s for s in fake.seen if s["method"] == "POST"]
    assert posts and posts[-1]["path"].startswith(fake.url(kind)[len(fake.host) :])
    assert f"Runs on GW {kind}: helpers." in hist
    rows = [json.loads(x) for x in (root / ".orch/run" / keystart.SPEND_LOG).read_text().splitlines()]
    assert rows[-1]["account"] == f"GW {kind}"
    if tool == "claude":
        assert rows[-1]["usd"] == round((1000 * 3.0 + 200 * 15.0) / 1_000_000, 6)
    else:
        assert rows[-1]["tokens"] == 1200  # the tool says tokens, no model price
    for d, _, files in os.walk(root):
        for name in files:
            p = Path(d) / name
            try:
                data = p.read_bytes()
            except FileNotFoundError:
                continue  # a background writer renamed its .tmp file away during the walk
            assert TOKEN.encode() not in data, f"the key is in {p}"


def test_a_tool_that_does_not_speak_the_kind_cannot_start_on_it(kinds_ws, run):
    root, _ = kinds_ws
    tid = json.loads(run("ticket", "new", "Wrong tool", "--json", "--by", "human:t")[1])["id"]
    with pytest.raises(Refused) as e:
        keystart.check(
            root, "claude", {"account": "GW", "key": "usage-gateway-openai", "why": ""}, picked=True
        )
    assert "this kind of model gateway" in str(e.value)
    assert (
        keystart.check(
            root, "codex", {"account": "GW", "key": "usage-gateway-openai", "why": ""}, picked=True
        )["via"]
        == "gateway"
    )
    del tid


def test_the_kind_is_a_plain_word_the_hider_leaves_but_the_rest_stays_hidden(kinds_ws):
    root, _ = kinds_ws
    needles = keystore.all_needles(root)
    for kind in gateway.KINDS:
        value = needles[f"usage-gateway-{kind}"]
        assert "kind" not in value and value["token"] == TOKEN


def test_health_of_a_wrong_address_is_not_ok(fake):
    cfg = gateway.parse(gateway.value(fake.host + "/nowhere", TOKEN, MODELS))
    r = gateway.health(cfg)
    assert r["ok"] is False and r["state"] == "address"


def test_a_redirect_is_never_followed_with_the_key():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.append({k.lower(): v for k, v in self.headers.items()})
            if self.path.startswith("/gw/"):
                self.send_response(302)
                self.send_header("Location", "/elsewhere/v1/models")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/gw"
        r = gateway.health(gateway.parse(gateway.value(url, TOKEN, MODELS)))
        assert r["ok"] is False and r["state"] == "address"
        assert len(seen) == 1  # the other address was never asked, so it never saw the key
    finally:
        srv.shutdown()
        srv.server_close()
