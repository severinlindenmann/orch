"""Live sessions, Chat and subagents through a model gateway (ORCH-4376, part 2 of ORCH-3949).

A gateway key with its own token may start a live session: the pane's wrapper reads the key and hands the
gateway's address, token and model names to the tool's process alone (never tmux's arguments or environment,
never a log); the session's spend is counted from the tool's conversation files (its subagents' files too)
every minute on the account the start picked. A gateway that signs in as a service principal stays one
step at a time and the ticket says why. Tested against the stand-in gateway of test_gateway.py and a fake
`claude` that calls it, also from a child process (as a subagent's tool call would)."""

import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from test_gateway import HEADERS, MODELS, TOKEN, StandIn

from orch import config, gateway, keystart, keystore, livespend, runs, runs_live, startask, tickets

KEY = "usage-gateway-live01"
SP_KEY = "usage-gateway-sp0001"
needs_tmux = pytest.mark.skipif(
    os.name == "nt" or not shutil.which("tmux"), reason="live runs need tmux (not on Windows)"
)

# The fake tool: calls the gateway with what it got, starts a child process that calls it too (the way a
# subagent's work reaches the gateway: the same process tree, the same environment), writes its
# conversation file and a subagent's file like Claude Code does, then waits until the test lets it end.
FAKE = r"""
import json, os, re, subprocess, sys, time, urllib.request
args = sys.argv[1:]
if args[:1] == ["--help"]:
    print("choices: auto"); sys.exit(0)
if args[:1] == ["--version"]:
    print("2.1.0 (Claude Code)"); sys.exit(0)
CALL = '''
import json, os, urllib.request
base, token = os.environ["ANTHROPIC_BASE_URL"], os.environ["ANTHROPIC_AUTH_TOKEN"]
req = urllib.request.Request(base + "/v1/messages", method="POST", data=json.dumps(
    {"model": os.environ["ANTHROPIC_DEFAULT_SONNET_MODEL"], "max_tokens": 5,
     "messages": [{"role": "user", "content": "x"}]}).encode())
req.add_header("Authorization", "Bearer " + token)
req.add_header("Content-Type", "application/json")
for line in filter(None, os.environ.get("ANTHROPIC_CUSTOM_HEADERS", "").splitlines()):
    k, v = line.split(": ", 1); req.add_header(k, v)
print(json.loads(urllib.request.urlopen(req, timeout=10).read())["model"])
'''
token = os.environ.get("ANTHROPIC_AUTH_TOKEN", "")
own = subprocess.run([sys.executable, "-c", CALL], capture_output=True, text=True)
child = subprocess.run([sys.executable, "-c", CALL], capture_output=True, text=True)  # a subagent's call
sid = args[args.index("--session-id") + 1] if "--session-id" in args else args[args.index("--resume") + 1]
home = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.environ["HOME"], ".claude")
folder = os.path.join(home, "projects", re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(os.getcwd())))
os.makedirs(os.path.join(folder, sid, "subagents"), exist_ok=True)
def msg(mid, model, i, o):
    return json.dumps({"type": "assistant", "message": {"id": mid, "model": model,
                       "usage": {"input_tokens": i, "output_tokens": o}}}) + "\n"
with open(os.path.join(folder, sid + ".jsonl"), "a") as f:
    f.write(json.dumps({"type": "user", "message": {"content": "hi"}}) + "\n")
    f.write(msg("m1", "claude-sonnet-4-5", 1000, 50))   # streamed: the same message twice, counted once
    f.write(msg("m1", "claude-sonnet-4-5", 1000, 200))
with open(os.path.join(folder, sid, "subagents", "agent-a1.jsonl"), "a") as f:
    f.write(msg("s1", "claude-haiku-4-5", 2000, 100))
rep = {"args": args, "own": own.returncode, "child": child.returncode, "child_out": child.stdout.strip(),
       "token_in": sorted(k for k, v in os.environ.items() if token and token in v),
       "inherited": [k for k in ("ANTHROPIC_API_KEY",) if k in os.environ]}
open(os.environ["FAKE_REPORT"], "a").write(json.dumps(rep) + "\n")
end = time.monotonic() + 60
while not os.path.exists(os.environ["FAKE_EXIT"]) and time.monotonic() < end:
    time.sleep(0.05)
"""
USD = (1000 * 3.0 + 200 * 15.0 + 2000 * 1.0 + 100 * 5.0) / 1_000_000  # sonnet-4 + haiku-4 rows, m1 once


@pytest.fixture
def live_gw(proj, run, subprocess_home, tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("the fake helper is a shell stub")
    s = StandIn()
    d = tmp_path / "fakebin"
    d.mkdir()
    f = d / "claude"
    f.write_text(f"#!{sys.executable}\n" + FAKE)
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    report, done = tmp_path / "fake-report.jsonl", tmp_path / "fake-exit"
    monkeypatch.setenv("PATH", str(d) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("FAKE_REPORT", str(report))
    monkeypatch.setenv("FAKE_EXIT", str(done))
    monkeypatch.setenv("ORCH_CMD", f"{shlex.quote(sys.executable)} -m orch")
    monkeypatch.setenv("ORCH_LIVE_SPEND_SECONDS", "0.3")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "inherited-value-that-must-not-reach-the-helper")
    for k in ("ORCH_RUN", "ORCH_TICKET"):
        monkeypatch.delenv(k, raising=False)
    root = Path(tempfile.mkdtemp(prefix="pytest-gwlive-", dir=subprocess_home.parent))
    monkeypatch.chdir(root)
    keystore.add(root, KEY, "json", gateway.value(s.base, TOKEN, MODELS, HEADERS))
    config.set_key(root, "workspace", "agent", "claude")
    config.set_permissions(root, "ask")
    monkeypatch.setattr(startask, "askers", lambda r: {"usage": {"run": "x"}})
    pick = {"go": True, "account": "Databricks EU", "keyname": KEY, "say": "Runs on it."}
    monkeypatch.setattr(startask, "_ask", lambda *a: pick)
    yield root, s, report, done
    if shutil.which("tmux"):
        runs_live.tmux(root, "kill-server")
    s.close()
    shutil.rmtree(root, ignore_errors=True)


def _until(fn, timeout=30.0, what=""):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError(f"timed out: {what}")


def _rows(root):
    p = root / ".orch" / "run" / keystart.SPEND_LOG
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def _counted(root, account="Databricks EU"):
    last = {}
    for r in _rows(root):
        if r["account"] == account:
            last[r["id"]] = r
    return round(sum(r["usd"] or 0 for r in last.values()), 6), last


def _history(root, tid):
    return [h.get("text", "") for h in tickets.load(root, tid).get("history", [])]


def _no_token_outside_the_tool(root, tid):
    """tmux's server and session environment, every process's arguments: never the token."""
    for scope in (["-g"], ["-t", runs_live.target(tid)]):
        r = runs_live.tmux(root, "show-environment", *scope)
        assert r.returncode == 0 and TOKEN not in r.stdout, scope
    ps = subprocess.run(["ps", "-axww", "-o", "command="], capture_output=True, text=True).stdout
    assert not [ln[:150] for ln in ps.splitlines() if TOKEN in ln]


def _no_token_in_files(root):
    for d, _, files in os.walk(root):
        for name in files:
            p = Path(d) / name
            assert TOKEN.encode() not in p.read_bytes(), f"the token is in {p}"


def _live_through_the_gateway(root, s, report, done, tid, start):
    rec = start()
    assert rec["mode"] == "live", rec
    assert runs.read(root, tid)["credit"]["account"] == "Databricks EU"
    rep = _until(lambda: report.exists() and report.read_text().strip(), what="the fake tool ran")
    rep = json.loads(rep.splitlines()[-1])
    assert rep["own"] == 0 and rep["child"] == 0  # the tool and its child both reached the gateway
    assert rep["child_out"] == MODELS["sonnet"]
    assert rep["token_in"] == ["ANTHROPIC_AUTH_TOKEN"] and rep["inherited"] == []
    assert TOKEN not in " ".join(rep["args"])
    assert len([x for x in s.seen if x["headers"]["authorization"] == "Bearer " + TOKEN]) >= 2
    # counted while it runs, on the account Usage picked
    _until(lambda: _counted(root)[0] == round(USD, 6), what="the spend while the session runs")
    _no_token_outside_the_tool(root, tid)
    done.write_text("")
    _until(lambda: runs.read(root, tid) is None, what="the session ended")
    hist = _until(lambda: [h for h in _history(root, tid) if h.startswith("Spent ")] and _history(root, tid))
    assert "Runs on Databricks EU: Runs on it." in hist
    assert f"Spent {keystart.money(USD)} dollars on Databricks EU." in hist
    usd, rows = _counted(root)
    assert usd == round(USD, 6) and all(r["usd"] is not None for r in rows.values())
    assert {r["ticket"] for r in rows.values()} == {tid}
    _no_token_in_files(root)


@needs_tmux
def test_a_live_session_with_a_subagent_runs_through_the_gateway_and_its_spend_is_counted(live_gw):
    root, s, report, done = live_gw
    tid = tickets.create(root, "Sum the report", "human:t")["id"]
    _live_through_the_gateway(root, s, report, done, tid, lambda: runs.start(root, tid, "human:t"))


@needs_tmux
@pytest.mark.parametrize("closed", [False, True], ids=["stopped", "ticket done"])
def test_a_session_orch_stops_in_its_first_minute_writes_its_spend_and_the_line(live_gw, monkeypatch, closed):
    """ORCH-4850: Stop ends the pane's wrapper with the terminal, before its own last look."""
    root, _, report, _ = live_gw
    monkeypatch.setenv("ORCH_LIVE_SPEND_SECONDS", "600")  # no look while it runs
    tid = tickets.create(root, "x", "human:t")["id"]
    assert runs.start(root, tid, "human:t")["mode"] == "live"
    _until(lambda: report.exists() and report.read_text().strip(), what="the fake tool ran")
    assert [r["usd"] for r in _rows(root)] == [None]
    if closed:
        tickets.apply_op(root, tid, lambda t: t.update(status="done"), by=tickets.SYSTEM)
    assert runs_live.stop(root, tid)
    usd, rows = _counted(root)
    assert usd == round(USD, 6) and all(r["usd"] is not None for r in rows.values())
    said = [h for h in _history(root, tid) if h.startswith("Spen")]
    assert said == [f"Spent {keystart.money(USD)} dollars on Databricks EU."]
    assert not list(runs.run_dir(root).glob("spend-*.json"))


@needs_tmux
def test_a_chat_turn_runs_live_through_the_gateway(live_gw):
    """Chat is a live session of the hidden General ticket: a message there starts it through the gateway."""
    root, s, report, done = live_gw
    gid = tickets.ensure_general(root, "human:t")
    _live_through_the_gateway(root, s, report, done, gid, lambda: runs.start(root, gid, "human:t"))


@needs_tmux
def test_a_key_that_cannot_be_read_stops_the_live_start_with_plain_words(live_gw, monkeypatch):
    root, _, report, _ = live_gw
    keystore.add(root, KEY, "json", json.dumps({"kind": "anthropic", "url": "https://gw.example.test"}))
    monkeypatch.setattr(keystart, "live_refusal", lambda r, c: None)  # judged before the key went bad
    tid = tickets.create(root, "x", "human:t")["id"]
    assert runs.start(root, tid, "human:t")["mode"] == "live"
    _until(lambda: runs.read(root, tid) is None, what="the wrapper refused the key")
    why = tickets.load(root, tid)["waiting_on"]["ref"]  # the ticket waits with the reason, not Working
    assert why.startswith("orch could not hand the API key to the helper: ") and not report.exists()


def test_a_service_principal_stays_one_step_at_a_time_and_the_ticket_says_why(live_gw, monkeypatch):
    root, *_ = live_gw
    sp = {"kind": "databricks", "url": "https://adb-1.azuredatabricks.net/ai-gateway/anthropic",
          "client_id": "cid-1", "client_secret": "csecret-not-real-0001", "models": MODELS}  # fmt: skip
    keystore.add(root, SP_KEY, "json", json.dumps(sp))
    monkeypatch.setattr(
        startask, "_ask", lambda *a: {"go": True, "account": "Databricks SP", "keyname": SP_KEY}
    )
    monkeypatch.setattr(runs_live, "available", lambda a: True)  # tmux or not: a live start was possible
    tid = tickets.create(root, "x", "human:t")["id"]
    rec = runs.start(root, tid, "human:t")
    assert rec["mode"] == "oneshot"
    assert keystart.SP_ONE_STEP in _history(root, tid)
    _until(lambda: runs.read(root, tid) is None, what="the step ended")  # its sign-in fails: no network


def test_a_plain_api_key_still_works_one_step_at_a_time(proj):
    assert keystart.live_refusal(proj, {"account": "A", "key": "k"}) == keystart.KEY_ONE_STEP


# ---- the meter: offsets, subagents, a continued conversation, unknown (no tmux) --------------------------

SID = "0b9f5a52-4f4e-4a43-9a43-3c8f6b2b1c11"


def _msg(mid, model, i, o):
    return json.dumps({"type": "assistant", "message": {"id": mid, "model": model,
                       "usage": {"input_tokens": i, "output_tokens": o}}}) + "\n"  # fmt: skip


@pytest.fixture
def meter_ws(proj, tmp_path, tmp_path_factory):
    # the tool's home sits next to the test folder, not inside it: the folder name below repeats the whole
    # test path, and nested twice it passes Windows' 260-character limit (WinError 206)
    home = tmp_path_factory.mktemp("m")
    work = proj
    folder = home / "projects" / __import__("re").sub(r"[^A-Za-z0-9]", "-", str(work.resolve()))
    (folder / SID / "subagents").mkdir(parents=True)
    env = {"CLAUDE_CONFIG_DIR": str(home), "HOME": str(tmp_path), "ANTHROPIC_AUTH_TOKEN": TOKEN}
    return proj, env, folder


def test_the_meter_counts_only_new_whole_lines_and_each_message_once(meter_ws):
    root, env, folder = meter_ws
    main = folder / f"{SID}.jsonl"
    main.write_text(_msg("old", "claude-sonnet-4-5", 10**6, 0))  # before the start: a continued session
    m = livespend.Meter(root, "t_abc123", "r1", "claude", {"account": "GW"}, env, root, [SID])
    assert TOKEN not in json.dumps(m._env)  # only where the tool writes is kept, never the token
    m.start()
    assert m.look() == 0 and m.found
    with main.open("a") as f:
        f.write(_msg("a", "claude-sonnet-4-5", 1000, 0))
        f.write('{"type": "assistant", "message": {"id": "b"')  # still being written
    assert m.look() == pytest.approx(0.003)
    with main.open("a") as f:
        f.write(', "model": "claude-sonnet-4-5", "usage": {"input_tokens": 0, "output_tokens": 1000}}}\n')
        f.write(_msg("a", "claude-sonnet-4-5", 1000, 1000))  # message a again, with more output
    (folder / SID / "subagents" / "agent-x.jsonl").write_text(_msg("s", "claude-haiku-4-5", 1000, 0))
    assert m.look() == pytest.approx(0.015 + 0.015 + 0.001)
    usd, rows = _counted(root, "GW")
    assert usd == pytest.approx(0.034) and rows["r1:live"]["usd"] == 0.0
    assert [r["id"] for r in _rows(root)] == ["r1:live", "r1:live", "r1:live1", "r1:live2"]
    assert m.turns() == [{"usd": pytest.approx(0.034), "tokens": 4000}]


def test_a_session_whose_conversation_is_never_found_stays_unknown(meter_ws):
    root, env, _ = meter_ws
    m = livespend.Meter(root, "t_abc123", "r2", "claude", {"account": "GW"}, env, root, [])
    m.start()
    m.look(["11111111-2222-4333-8444-555555555555"])
    assert _rows(root)[-1] == {**_rows(root)[-1], "id": "r2:live", "usd": None}
    assert m.turns() == [{"usd": None, "tokens": None}]
    assert keystart.end_line({"account": "GW"}, m.turns()).startswith("Spend on GW unknown")


def test_an_account_with_nothing_left_stops_the_live_session_with_plain_words(proj, monkeypatch):
    import threading

    tid = tickets.create(proj, "x", "human:t")["id"]
    monkeypatch.setenv("ORCH_LIVE_SPEND_SECONDS", "0.2")

    class FakeMeter:
        n = 0

        def totals(self):
            return (0.5 * self.n, 1000 * self.n, 0)

        def look(self, sessions=()):
            self.n += 1
            return 0.5

    class FakeProc:
        stopped = False

        def terminate(self):
            self.stopped = True

    def refuse(*a, **k):
        raise startask.Wait("usage", "Databricks EU has nothing left this month.", None)

    monkeypatch.setattr(startask, "ask", refuse)
    proc = FakeProc()
    t = threading.Thread(
        target=runs._count_live,
        args=(proj, tid, "r1", "claude", {"account": "Databricks EU"}, FakeMeter(), proc, threading.Event()),
    )
    t.start()
    t.join(10)
    assert not t.is_alive() and proc.stopped
    assert (
        "orch stopped the live session on Databricks EU: Databricks EU has nothing left this month."
        in _history(proj, tid)
    )


def test_an_older_conversation_seen_later_is_never_billed_again(meter_ws):
    root, env, folder = meter_ws
    old = "22222222-3333-4444-8555-666666666666"
    (folder / f"{old}.jsonl").write_text(_msg("x", "claude-opus-4-5", 10**6, 10**6))
    m = livespend.Meter(root, "t_abc123", "r3", "claude", {"account": "GW"}, env, root, [SID])
    m.start()
    assert (
        m.look([old]) == 0
    )  # the ticket still names the older conversation: what it holds is not this run's
    with (folder / f"{old}.jsonl").open("a") as f:
        f.write(_msg("y", "claude-sonnet-4-5", 1000, 0))  # this run wrote on in it: counted
    assert m.look([old]) == pytest.approx(0.003)


def test_tokens_of_a_model_with_no_price_are_unknown_never_zero(meter_ws):
    root, env, folder = meter_ws
    m = livespend.Meter(root, "t_abc123", "r4", "claude", {"account": "GW"}, env, root, [SID])
    m.start()
    (folder / f"{SID}.jsonl").write_text(
        _msg("a", "claude-sonnet-4-5", 1000, 0) + _msg("b", "gw-mystery-model", 5000, 0)
    )
    m.look()
    rows = [r for r in _rows(root) if r["id"].startswith("r4:live") and r["id"] != "r4:live"]
    assert [(r["usd"], r.get("tokens")) for r in rows] == [(0.003, 1000), (None, 5000)]
    assert keystart.end_line({"account": "GW"}, m.turns()).startswith(
        f"Spent at least {keystart.money(0.003)} dollars on GW"
    )


def test_a_line_longer_than_one_look_reads_is_passed_over(meter_ws, monkeypatch):
    root, env, folder = meter_ws
    monkeypatch.setattr(livespend, "READ_MAX", 64)
    main = folder / f"{SID}.jsonl"
    # bytes, not text: on Windows text mode writes \r\n and the offsets would be off by one
    main.write_bytes(b'{"type": "user", "picture": "' + b"A" * 300 + b'"}\n')
    m = livespend.Meter(root, "t_abc123", "r5", "claude", {"account": "GW"}, env, root, [])
    m.add_session(SID, at_start=True)
    m.offsets.clear()  # as if the file came after the start
    for _ in range(8):
        m.look()
    with main.open("ab") as f:
        f.write((_msg("a", "claude-haiku-4-5", 1000, 0)[:63] + "\n").encode())  # short lines from here on
    m.look()
    assert m.offsets[str(main)] == main.stat().st_size  # not stuck at the long line


def test_unknown_price_tokens_and_quiet_minutes_still_ask_the_account(proj, monkeypatch):
    """Tokens of a model with no price count as new work (unknown dollars are not free), and a session with
    nothing new is asked again every CHECK_EVERY looks."""
    import threading

    tid = tickets.create(proj, "x", "human:t")["id"]
    monkeypatch.setenv("ORCH_LIVE_SPEND_SECONDS", "0.2")
    monkeypatch.setattr(livespend, "CHECK_EVERY", 3)
    asked = []

    class Meter:
        n = 0

        def totals(self):
            return (0.0, 0, 5000 if self.n else 0)  # only unpriced tokens, after the first look

        def look(self, sessions=()):
            self.n += 1
            return 0.0

    def ask(*a, **k):
        asked.append(1)
        if len(asked) == 2:
            raise startask.Wait("usage", "GW has nothing left.", None)

    class Proc:
        stopped = False

        def terminate(self):
            self.stopped = True

    monkeypatch.setattr(startask, "ask", ask)
    proc = Proc()
    t = threading.Thread(
        target=runs._count_live,
        args=(proj, tid, "r1", "claude", {"account": "GW"}, Meter(), proc, threading.Event()),
    )
    t.start()
    t.join(10)
    # look 1: unpriced tokens came in -> asked; looks 2-3 quiet; look 4 (third quiet) -> asked, refused
    assert len(asked) == 2 and proc.stopped


def test_the_last_look_of_a_stopped_session_writes_only_what_is_missing(meter_ws):
    root, env, folder = meter_ws
    main = folder / f"{SID}.jsonl"
    main.write_text(_msg("old", "claude-sonnet-4-5", 10**6, 0))  # before the start: never this run's
    tid = tickets.create(root, "x", "human:t")["id"]
    m = livespend.Meter(root, tid, "r9", "claude", {"account": "GW"}, env, root, [SID])
    m.start()
    state = livespend._state_path(root, "r9")
    assert TOKEN not in state.read_text()
    with main.open("a") as f:
        f.write(_msg("a", "claude-sonnet-4-5", 1000, 0))
    m.look()  # the wrapper's look of the minute; then it is gone
    with main.open("a") as f:
        f.write(_msg("a", "claude-sonnet-4-5", 1000, 100) + _msg("b", "gw-mystery-model", 50, 0))
    livespend.finish(root, "r9")
    usd, rows = _counted(root, "GW")
    assert usd == pytest.approx(0.0045)
    assert [(k, r["usd"], r.get("tokens")) for k, r in rows.items()] == [
        ("r9:live", 0.0, None), ("r9:live1", 0.003, 1000), ("r9:live2", 0.0015, 100), ("r9:live3", None, 50)
    ]  # fmt: skip
    before = (len(_rows(root)), _history(root, tid))
    livespend.finish(root, "r9")  # again: nothing is left to count or say
    assert (len(_rows(root)), _history(root, tid)) == before and not state.exists()
