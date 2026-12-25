"""ORCH-4671: an MCP server's app is kept as one file named by its hash, and reaches only its own server's app
tools, through one checked and logged way."""

import json
import stat
import subprocess
import sys

import pytest

from orch import mcpapps, mcplist

PAGE = "<!doctype html><p>Weather ☀"
TOOLS = [
    {"name": "refresh", "annotations": {"readOnlyHint": True}, "_meta": {"ui": {"visibility": ["app"]}}},
    {"name": "book", "title": "Book  a\ntrip"},
    {"name": "internal", "_meta": {"ui": {"visibility": ["model"]}}},
    {"name": "bad name"},
    "junk",
]


@pytest.fixture
def app(tmp_path, monkeypatch):
    (tmp_path / ".orch").mkdir()
    monkeypatch.setattr(mcplist, "handed", lambda root: {"weather": {}})
    monkeypatch.setattr(mcpapps, "_RECENT", {})
    return mcpapps.keep(tmp_path, "weather", PAGE, {"csp": {}}, TOOLS)


def _log(root):
    p = root / ".orch" / "local" / "mcp-calls.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.is_file() else []


def _via(calls):
    def via(root, server, method, params):
        calls.append((server, method, params))
        return {"content": []}

    return via


def test_the_tools_an_app_may_call():
    got = mcpapps.app_tools(TOOLS)
    assert got == {
        "refresh": {"title": "refresh", "read_only": True},
        "book": {"title": "Book a trip", "read_only": False},
    }
    assert mcpapps.app_tools(None) == {}


def test_kept_and_found_only_unchanged(tmp_path, app):
    doc = mcpapps.load(tmp_path, app)
    assert doc["html"] == PAGE and doc["server"] == "weather" and set(doc["tools"]) == {"refresh", "book"}
    assert mcpapps.keep(tmp_path, "weather", PAGE, {"csp": {}}, TOOLS) == app
    f = tmp_path / ".orch" / "local" / "mcp-apps" / f"{app}.json"
    if sys.platform != "win32":
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
    f.write_text(f.read_text(encoding="utf-8").replace("weather", "another"), encoding="utf-8")
    assert mcpapps.load(tmp_path, app) is None
    for bad in ("../" + app, app.upper() + "x", "", None, 3):
        assert mcpapps.load(tmp_path, bad) is None


def test_the_same_page_of_another_server_is_another_app(tmp_path, app):
    other = mcpapps.keep(tmp_path, "other", PAGE, {"csp": {"connectDomains": ["https://other.example"]}}, [])
    assert other != app
    assert mcpapps.load(tmp_path, app)["ui"] == {"csp": {}}


def test_a_page_too_large_is_not_kept(tmp_path):
    with pytest.raises(ValueError):
        mcpapps.keep(tmp_path, "weather", "x" * (mcpapps.MAX_PAGE + 1))
    assert not (tmp_path / ".orch").exists()


def test_git_never_sees_what_is_kept(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".orch").mkdir()
    monkeypatch.setattr(mcplist, "handed", lambda root: {})
    app = mcpapps.keep(tmp_path, "weather", PAGE, {}, TOOLS)
    with pytest.raises(mcpapps.Refused):
        mcpapps.call(tmp_path, app, "tools/call", "refresh")
    out = subprocess.run(
        ["git", "-C", str(tmp_path), "status", "--porcelain", "-uall"], capture_output=True, text=True
    )
    assert _log(tmp_path) and "mcp" not in out.stdout


def test_a_read_only_tool_runs_and_is_logged_without_its_contents(tmp_path, app):
    calls = []
    got = mcpapps.call(tmp_path, app, "tools/call", "refresh", {"city": "Bern"}, via=_via(calls))
    assert got == {"result": {"content": []}}
    assert calls == [("weather", "tools/call", {"name": "refresh", "arguments": {"city": "Bern"}})]
    before, line = _log(tmp_path)
    assert before["outcome"] == "sent"
    assert (line["from"], line["server"], line["tool"], line["outcome"]) == (
        "app",
        "weather",
        "refresh",
        "ok",
    )
    assert len(line["arguments_sha256"]) == 64 and "Bern" not in json.dumps(line)


def test_any_other_tool_asks_first_every_time(tmp_path, app):
    calls = []
    ask = {"ask": {"tool": "book", "title": "Book a trip"}}
    assert mcpapps.call(tmp_path, app, "tools/call", "book", via=_via(calls)) == ask
    assert mcpapps.call(tmp_path, app, "tools/call", "book", yes="yes", via=_via(calls)) == ask
    assert calls == []
    assert mcpapps.call(tmp_path, app, "tools/call", "book", yes=True, via=_via(calls))["result"]
    assert mcpapps.call(tmp_path, app, "tools/call", "book", via=_via(calls)) == ask
    assert [x["outcome"] for x in _log(tmp_path)] == ["asked", "asked", "sent", "ok", "asked"]


def test_the_log_names_who_said_yes(tmp_path, app):
    def broken(*a):
        raise OSError

    def run(name, via, **kw):
        mcpapps.call(tmp_path, app, "tools/call", name, by="human:anna", via=via, **kw)

    run("refresh", _via([]))  # needs no yes: nobody said one
    run("book", _via([]))  # only asked
    run("book", _via([]), yes=True)
    with pytest.raises(mcpapps.Refused):
        run("book", broken, yes=True)
    assert [(x["outcome"], x.get("yes_by")) for x in _log(tmp_path)] == [
        ("sent", None),
        ("ok", None),
        ("asked", None),
        ("sent", "human:anna"),
        ("ok", "human:anna"),
        ("sent", "human:anna"),
        ("failed", "human:anna"),
    ]


@pytest.mark.parametrize(
    "method,name,args",
    [
        ("tools/call", "internal", {}),  # only for the helper
        ("tools/call", "delete_all", {}),
        ("tools/call", None, {}),
        ("tools/call", "refresh", ["x"]),
        ("tools/call", "refresh", {"x": "y" * mcpapps.MAX_ARGS}),
        ("tools/call", "refresh", {"x": "\ud800"}),
        ("resources/read", "file:///etc/passwd", {}),
        ("resources/read", "ui://weather/\n", {}),
        ("prompts/get", "refresh", {}),
    ],
)
def test_what_an_app_may_not_do_is_refused_and_logged(tmp_path, app, method, name, args):
    calls = []
    with pytest.raises(mcpapps.Refused):
        mcpapps.call(tmp_path, app, method, name, args, yes=True, via=_via(calls))
    assert calls == [] and [x["outcome"] for x in _log(tmp_path)] == ["refused"]


def test_a_server_that_is_gone_and_an_unknown_app(tmp_path, app, monkeypatch):
    calls = []
    with pytest.raises(mcpapps.Refused, match="not kept"):
        mcpapps.call(tmp_path, "0" * 64, "tools/call", "refresh", via=_via(calls))
    monkeypatch.setattr(mcplist, "handed", lambda root: {})
    with pytest.raises(mcpapps.Refused, match="not connected"):
        mcpapps.call(tmp_path, app, "tools/call", "refresh", via=_via(calls))
    assert calls == []


def test_an_app_reads_its_servers_app_pages(tmp_path, app):
    calls = []
    mcpapps.call(tmp_path, app, "resources/read", "ui://weather/map", via=_via(calls))
    assert calls == [("weather", "resources/read", {"uri": "ui://weather/map"})]


def test_the_rate_is_per_app_and_minute(tmp_path, app):
    calls = []

    def go(t):
        mcpapps.call(tmp_path, app, "tools/call", "refresh", via=_via(calls), now=t)

    for i in range(mcpapps.RATE):
        go(100 + i)
    with pytest.raises(mcpapps.Refused, match="Too many"):
        go(120)
    go(161.5)
    assert len(calls) == mcpapps.RATE + 1


def test_a_failing_server_is_one_plain_text(tmp_path, app):
    def broken(*a):
        raise OSError("token abc at https://internal")

    with pytest.raises(mcpapps.Refused) as e:
        mcpapps.call(tmp_path, app, "tools/call", "refresh", via=broken)
    assert str(e.value) == "The server did not answer."
    for odd in ("text", {"x": "y" * mcpapps.MAX_ANSWER}, {"x": object()}):
        with pytest.raises(mcpapps.Refused):
            mcpapps.call(tmp_path, app, "tools/call", "refresh", via=lambda *a, odd=odd: odd)
    assert [x["outcome"] for x in _log(tmp_path)] == ["sent", "failed"] * 4
    assert "abc" not in json.dumps(_log(tmp_path))


def test_a_call_that_cannot_be_written_down_is_not_made(tmp_path, app, monkeypatch):
    calls = []
    monkeypatch.setattr(mcpapps, "_write_line", lambda *a: (_ for _ in ()).throw(PermissionError()))
    with pytest.raises(mcpapps.Refused, match="written down"):
        mcpapps.call(tmp_path, app, "tools/call", "refresh", via=_via(calls))
    assert calls == []


def test_the_log_starts_over_when_it_is_full(tmp_path, app, monkeypatch):
    monkeypatch.setattr(mcpapps, "LOG_MAX", 500)
    for i in range(4):
        mcpapps.call(tmp_path, app, "tools/call", "refresh", via=_via([]), now=i)
    assert (tmp_path / ".orch" / "local" / "mcp-calls.1.jsonl").is_file()
    assert 1 <= len(_log(tmp_path)) < 8


def test_a_tool_the_workspace_blocked_is_refused_and_logged_before_any_question(tmp_path, app, monkeypatch):
    """ORCH-5082: the app was kept before the tool was blocked; the person is not asked for it either."""
    monkeypatch.setattr(mcplist, "handed", lambda root: {"weather": {"blocked_tools": ["book", "refresh"]}})
    calls = []
    for name, yes in (("book", False), ("book", True), ("refresh", False)):
        with pytest.raises(mcpapps.Refused, match="blocked"):
            mcpapps.call(tmp_path, app, "tools/call", name, yes=yes, via=_via(calls))
    assert calls == [] and [(x["tool"], x["outcome"]) for x in _log(tmp_path)] == [
        ("book", "refused"),
        ("book", "refused"),
        ("refresh", "refused"),
    ]
