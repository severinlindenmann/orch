"""The Health card on Home (ORCH-4649): relay, publish, the base branch's checks and the merge queue in one row."""

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from orch_pull_requests import cli, health, store

NOW = float(int(time.time()))
PR = "https://github.com/acme/app/pull/7"
MARK = "made-up-for-this-test"
GREEN = {"workflowName": "ci", "conclusion": "success"}
RED = {"workflowName": "docs", "conclusion": "failure"}


class Hub:
    def __init__(self, runs):
        self.runs, self.asked = runs, []

    def __call__(self):
        return self

    def base_runs(self, repo, base):
        self.asked.append((repo, base))
        return self.runs


@pytest.fixture
def on(ws, monkeypatch):
    """Turn relay or publish on: listed as active, and connected to an address."""
    from orch import addons

    active = {"pull-requests": {}}
    monkeypatch.setattr(addons, "active", lambda root: active)

    def turn_on(name, url, connected=True):
        active[name] = {}
        if connected:
            d = ws / ".orch" / "secrets"
            d.mkdir(exist_ok=True)
            doc = {"url": url, "workspace": "ws_x", "token": MARK}
            (d / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")

    turn_on.active = active
    return turn_on


@pytest.fixture
def server():
    """A server on this computer: /health answers `answer`; what it was asked is kept."""
    seen = []

    class H(BaseHTTPRequestHandler):
        answer = (200, b"ok develop-1\n")

        def do_GET(self):
            seen.append((self.path, dict(self.headers)))
            self.send_response(self.answer[0])
            self.end_headers()
            self.wfile.write(self.answer[1])

        def log_message(self, *a):
            pass

    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    s.url, s.seen, s.handler = f"http://127.0.0.1:{s.server_port}", seen, H
    yield s
    s.shutdown()
    s.server_close()


def labels(ws, now=NOW):
    v = health.view(ws, now)
    assert [b["type"] for b in v["blocks"]] == ["chips"]  # one row
    return {c["label"]: c["tone"] for c in v["blocks"][0]["items"]}


def test_all_four_in_one_row(ws, on, server):
    on("relay", server.url)
    on("publish", server.url)
    store.add(ws, PR, None, "agent:x", base="develop")
    store.set_state(ws, PR, store.MERGED, "merged on green")
    hub = Hub([GREEN])
    assert health.tend(ws, hub, NOW) is True
    assert hub.asked == [("acme/app", "develop")]
    assert labels(ws) == {
        "Relay: works": "good", "Publish: works": "good", "develop: checks pass": "good",
        "Helpers: none working": "good", "Merge queue: nobody waiting, last merge under 1 min ago": "good",
    }  # fmt: skip
    assert [p for p, _ in server.seen] == ["/health", "/health"]
    assert MARK not in str(server.seen)  # an open address: no token leaves


def test_a_server_that_is_off_is_neither_asked_nor_named(ws, on, server):
    on("publish", server.url, connected=False)  # turned on, not connected yet
    health.tend(ws, Hub([]), NOW)
    assert server.seen == []
    assert labels(ws) == {"Helpers: none working": "good", "Merge queue: nobody waiting": "good"}
    assert health.load(ws)["servers"] == {} and health.load(ws)["base"] is None


def test_connected_but_turned_off_is_not_asked_and_leaves_the_row_at_once(ws, on, server):
    on("relay", server.url)
    health.tend(ws, Hub([]), NOW)
    assert "Relay: works" in labels(ws)
    del on.active["relay"]
    assert "Relay" not in str(labels(ws))
    health.tend(ws, Hub([]), NOW + 600)
    assert len(server.seen) == 1


@pytest.mark.parametrize("answer", [(502, b"bad gateway"), (200, b"<html>login</html>"), (200, b"")])
def test_a_server_that_does_not_say_ok(ws, on, server, answer):
    server.handler.answer = answer
    on("relay", server.url)
    health.tend(ws, Hub([]), NOW)
    assert labels(ws)["Relay: no answer"] == "bad"


def test_a_server_that_is_down(ws, on):
    on("relay", "http://127.0.0.1:9")
    health.tend(ws, Hub([]), NOW)
    assert labels(ws)["Relay: no answer"] == "bad"


@pytest.mark.parametrize(
    "runs, label, tone",
    [
        ([GREEN, RED], "develop: checks fail", "bad"),
        ([{"workflowName": "ci", "conclusion": "startup_failure"}], "develop: checks fail", "bad"),
        (None, "develop: not known", "neutral"),  # GitHub did not answer
        ([], "develop: not known", "neutral"),  # nothing finished yet: never green
    ],
)
def test_the_base_branch(ws, on, runs, label, tone):
    store.add(ws, PR, None, "agent:x", base="develop")
    health.tend(ws, Hub(runs), NOW)
    assert labels(ws)[label] == tone


def test_no_gh_is_not_known(ws, on):
    store.add(ws, PR, None, "agent:x", base="develop")

    def no_gh():
        raise store.Refused("no gh")

    health.tend(ws, no_gh, NOW)
    assert labels(ws)["develop: not known"] == "neutral"


def test_the_queue_is_read_when_the_card_is_read(ws, on, monkeypatch, capsys):
    health.tend(ws, Hub([]), NOW)
    store.add(ws, PR, None, "agent:x", base="develop")
    assert labels(ws)["Merge queue: stopped, 1 waiting"] == "bad"
    assert cli.main(["queue", "check"]) == 1  # the same fact as the check after an update
    assert "1 pull requests wait and no merge queue runner" in capsys.readouterr().out
    monkeypatch.setattr(cli, "runner_alive", lambda root: True)
    assert labels(ws, time.time())["Merge queue: 1 waiting"] == "good"
    assert cli.main(["queue", "check"]) == 0
    block = {"checks": ["lint"], "groups": [], "since": store.now(), "retry_at": time.time() + 600}
    store.set_block(ws, "acme/app", "develop", block)
    assert labels(ws)["Merge queue: a check blocks it"] == "bad"


def test_it_asks_every_five_minutes_and_says_when_the_answer_is_old(ws, on):
    assert "not run yet" in health.view(ws, NOW)["notice"]
    assert health.tend(ws, Hub([]), NOW) is True
    assert health.tend(ws, Hub([]), NOW + health.EVERY_SECS - 1) is False
    assert "notice" not in health.view(ws, NOW + health.EVERY_SECS)
    assert "Not checked for a while" in health.view(ws, NOW + health.OLD_SECS + 1)["notice"]
    assert health.tend(ws, Hub([]), NOW + health.EVERY_SECS) is True


def test_an_old_answer_is_never_shown_as_good(ws, on, server):
    on("relay", server.url)
    store.add(ws, PR, None, "agent:x", base="develop")
    store.set_state(ws, PR, store.MERGED, "merged on green")
    health.tend(ws, Hub([GREEN]), NOW)
    got = labels(ws, NOW + health.OLD_SECS + 1)
    assert re.fullmatch(r"Merge queue: nobody waiting, last merge 1[45] min ago", list(got)[-1])  # read now
    assert got == {
        "Relay: not known": "neutral", "develop: not known": "neutral",
        "Helpers: none working": "good", list(got)[-1]: "good",
    }  # fmt: skip


def test_a_garbled_answer_or_a_broken_connection_file_is_no_answer(ws, on, monkeypatch):
    from http.client import BadStatusLine

    from orch import net

    def garbled(*a, **k):
        raise BadStatusLine("junk")

    on("relay", "http://127.0.0.1:9")
    on("publish", 7)
    monkeypatch.setattr(net, "call", garbled)
    health.tend(ws, Hub([]), NOW)
    assert labels(ws)["Relay: no answer"] == labels(ws)["Publish: no answer"] == "bad"


def test_a_broken_file_reads_as_not_checked_and_is_replaced(ws, on):
    store.folder(ws).mkdir(parents=True, exist_ok=True)
    health._file(ws).write_text("{broken", encoding="utf-8")
    assert "not run yet" in health.view(ws, NOW)["notice"]
    assert health.tend(ws, Hub([]), NOW) is True
    assert health.load(ws)["checked_at"]


def test_the_watcher_round_asks_and_a_failure_never_ends_it(ws, monkeypatch):
    from orch_pull_requests import poll

    done = []
    monkeypatch.setattr(poll, "once", lambda root: {"refreshed": [], "errors": {}})
    monkeypatch.setattr(cli, "_watch_round", lambda root: done.append("tend"))
    monkeypatch.setattr(health, "tend", lambda root, gh: done.append("health"))
    cli._round(ws)
    monkeypatch.setattr(health, "tend", lambda root, gh: 1 / 0)
    cli._round(ws)
    assert done == ["tend", "health", "tend"]  # merging first: a slow server never holds it up

    def merge_failed(root):
        raise RuntimeError("offline")

    monkeypatch.setattr(cli, "_watch_round", merge_failed)
    monkeypatch.setattr(health, "tend", lambda root, gh: done.append("health"))
    with pytest.raises(RuntimeError, match="offline"):
        cli._round(ws)
    assert done[-1] == "health"


def test_the_card_command_and_the_manifest(ws, on, capsys):
    from pathlib import Path

    from orch import addons

    health.tend(ws, Hub([]))
    assert cli.main(["health", "--json"]) == 0
    v = json.loads(capsys.readouterr().out)
    assert v["schema"] == "orch.addon-view/1" and "notice" not in v
    assert cli.main(["health"]) == 0
    assert capsys.readouterr().out == "Helpers: none working\nMerge queue: nobody waiting\n"
    m = addons.folder_manifest(Path(health.__file__).parents[2])
    assert m["home_card"] == [
        {"title": "Health", "args": ["health", "--json"], "size": "wide", "refresh": 60, "optional": False}
    ]


def test_the_managers_task_names_only_what_does_not_work(ws, on, monkeypatch, capsys):
    """ORCH-4698: `orch pull-requests manager-look health`."""
    monkeypatch.setattr(cli, "_root", lambda *_: ws)
    chips = [{"label": "Relay: no answer", "tone": "bad"}, {"label": "Merge queue: works", "tone": "good"}]
    card = {
        "blocks": [{"type": "chips", "items": chips}],
        "notice": "Not checked for a while.",
        "notice_tone": "warn",
    }
    monkeypatch.setattr(health, "view", lambda root, now=None: card)
    assert cli.main(["manager-look", "health"]) == 0
    found = json.loads(capsys.readouterr().out)["found"]
    assert [f["key"] for f in found] == ["Relay", "old"] and found[0]["line"] == "Relay: no answer"
