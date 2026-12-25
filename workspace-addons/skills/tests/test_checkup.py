"""The Health check card of the Skills page (ORCH-4795, before on the Insights page): what leaves the server, the
clicks the dashboard runs as the person, and the Home note. The health check itself is test_checkup_core.py."""

import http.client
import json
import threading

import pytest

from orch_skills import checkup, cli, server
from orch_skills import checkup_core as cc

HASH = "ab" * 32
PID = "pr_abcd1234"


def proposal(**over):
    base = {
        "id": PID, "kind": "skill.fix", "title": "Make the invoice skill check the date", "plain": "Adds one line.",
        "likely": False, "status": "tested",
        "tests": {"state": "passed", "cases_passed": 3, "cases": 3, "ran_at": "2026-11-15T07:00:00Z"},
        "target": {"kind": "skill", "name": "invoices", "source": "workspace", "version": "sha256:" + "0" * 64},
    }  # fmt: skip
    return {**base, **over}


LISTING = {
    "last": {"ticket": "t_chk123", "at": "2026-11-15T08:12:00Z", "runs": 412, "tickets": 38,
             "answered": True, "found": 3},
    "running": False, "weekly": "off",
    "proposals": [proposal(), proposal(id="pr_zzzz9999", status="proposed", likely=True)],
}  # fmt: skip


@pytest.fixture
def person(monkeypatch):
    """The dashboard's click: no helper tool in the environment."""
    monkeypatch.setattr(cli, "_a_helper_runs_this", lambda: False)


def act(ws, verb, target, by="human:anna"):
    return cli.main(["--dir", str(ws), "act", verb, "--by", by, "--json", "--", target])


@pytest.fixture
def ask(ws):
    srv = server.make_server(ws, 0, nonce="", vouch=lambda: ("person-word", "reader-word"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def get(path, **headers):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            c.request("GET", path, headers=headers or {"X-Orch-Person": "person-word"})
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    yield get
    srv.shutdown()
    srv.server_close()


@pytest.mark.parametrize(
    ("verb", "target", "call"),
    [
        ("health-test", PID, ("run_test", PID)),
        ("health-accept", PID, ("accept", PID)),
        ("health-undo", PID, ("rollback", PID)),
        ("health-dismiss", PID, ("reject", PID)),
        ("health-weekly", "on", ("weekly", True)),
        ("health-weekly", "off", ("weekly", False)),
        ("health-start", "health", ("start",)),
    ],
)
def test_each_click_runs_its_one_step(ws, person, monkeypatch, capsys, verb, target, call):
    seen = []
    monkeypatch.setattr(cc, call[0], lambda root, *a: seen.append((call[0], *a)) or {"id": PID})
    assert act(ws, verb, target) == 0
    assert seen == [call] and json.loads(capsys.readouterr().out) == {"changed": True}


def test_every_click_is_in_the_manifest_for_people_only():
    import tomllib
    from pathlib import Path

    acts = tomllib.loads((Path(cli.__file__).parent / "orch-addon.toml").read_text(encoding="utf-8"))["acts"]
    assert {v for v in acts if v.startswith("health-")} == set(cli.HEALTH)
    assert all(acts[v]["who"] == "people" for v in cli.HEALTH)


@pytest.mark.parametrize(
    ("verb", "target"),
    [
        ("health-test", "../x"),
        ("health-test", "pr_ABCD1234"),
        ("health-accept", "t_abc123"),
        ("health-accept", PID + "\n--by"),
        ("health-weekly", "yes"),
        ("health-start", PID),
        ("health-nope", PID),
    ],
)
def test_a_wrong_target_runs_nothing(ws, person, monkeypatch, capsys, verb, target):
    for name in ("start", "weekly", "run_test", "accept", "rollback", "reject"):
        monkeypatch.setattr(cc, name, lambda *a, **k: pytest.fail("ran"))
    assert act(ws, verb, target) == 2
    assert "error" in json.loads(capsys.readouterr().out)


def test_a_helper_never_decides(ws, monkeypatch, capsys):
    monkeypatch.setattr(cc, "accept", lambda *a: pytest.fail("ran"))
    monkeypatch.setattr(cli, "_a_helper_runs_this", lambda: True)
    assert act(ws, "health-accept", PID) == 2
    monkeypatch.setattr(cli, "_a_helper_runs_this", lambda: False)
    assert act(ws, "health-accept", PID, by="agent:claude") == 2
    assert "Only a person" in capsys.readouterr().out


@pytest.mark.parametrize("words", [["accept", PID], ["rollback", PID], ["reject", PID], ["weekly", "on"]])
def test_a_helper_cannot_decide_in_the_terminal_either(ws, monkeypatch, capsys, words):
    """`orch skills checkup accept` is the same decision as the card's click, so it has the same check."""
    ran = []
    monkeypatch.setattr(cli, "_a_helper_runs_this", lambda: True)
    monkeypatch.setattr(cli, "_checkup_run", lambda *a: ran.append(a) or {})
    assert cli.main(["--dir", str(ws), "checkup", *words]) != 0
    assert not ran and "Only a person decides" in capsys.readouterr().err


@pytest.mark.parametrize("words", [["list"], ["test", PID], ["start"]])
def test_a_helper_reads_tests_and_starts(ws, monkeypatch, words):
    ran = []
    monkeypatch.setattr(cli, "_a_helper_runs_this", lambda: True)
    monkeypatch.setattr(cli, "_checkup_run", lambda root, verb, target: ran.append(verb) or {})
    assert cli.main(["--dir", str(ws), "checkup", *words]) == 0 and ran == [words[0]]


def test_a_refusal_and_a_running_one_say_so(ws, person, monkeypatch, capsys):
    def stale(root, pid):
        raise cc.CheckupError("The skill changed since this was proposed.", "stale")

    monkeypatch.setattr(cc, "accept", stale)
    assert act(ws, "health-accept", PID) == 2
    assert json.loads(capsys.readouterr().out) == {"error": "The skill changed since this was proposed."}
    monkeypatch.setattr(cc, "start", lambda root: {"ticket": "t_chk123", "result": "busy"})
    assert act(ws, "health-start", "health") == 0
    assert json.loads(capsys.readouterr().out) == {"changed": False}


def test_the_card_read_is_whitelisted_and_needs_the_sign_in(ask, monkeypatch):
    dirty = json.loads(json.dumps(LISTING))
    dirty["proposals"][0]["change"] = {"files": [{"path": "SKILL.md", "after": "SECRET"}]}
    dirty["proposals"][0]["evidence"] = [{"ticket": "t_abc123"}]
    dirty["proposals"].append({"id": "../evil", "kind": "note", "title": "x", "plain": "y", "status": "proposed"})
    dirty["proposals"].append(proposal(id="pr_rejected1", status="rejected"))
    monkeypatch.setattr(cc, "listing", lambda root, light=False: dirty)
    assert ask("/api/health", Accept="*/*")[0] == 403
    assert ask(f"/api/health/{PID}", Accept="*/*")[0] == 403
    code, body = ask("/api/health")
    data = json.loads(body)
    assert code == 200 and b"SECRET" not in body and b"evidence" not in body
    assert [p["id"] for p in data["proposals"]] == [PID, "pr_zzzz9999"]
    assert data["last"]["answered"] is True and data["last"]["found"] == 3 and data["usage"] is False
    assert data["weekly"] == "off" and data["running"] is False and data["available"] is True
    assert set(data["proposals"][0]) == {"id", "kind", "title", "plain", "likely", "status", "tests", "target"}


def test_unreadable_means_no_card(ws, monkeypatch):
    def broken(root, light=False):
        raise cc.CheckupError("The check-up file cannot be read.", "not_available")

    monkeypatch.setattr(cc, "listing", broken)
    assert checkup.page(ws) == {"available": False}
    assert checkup.build_checkup({"proposals": "x"}) == checkup.build_checkup(None) == {"available": False}
    assert checkup.build_checkup({"proposals": [], "weekly": "maybe"})["weekly"] == "unavailable"


def test_one_proposal_with_its_change_and_no_hash(ask, monkeypatch):
    diff = [{"path": "SKILL.md", "before_text": "a\n", "after": "b\n"}]
    monkeypatch.setattr(cc, "show", lambda root, pid: {**proposal(), "hash": HASH, "diff": diff})
    code, body = ask(f"/api/health/{PID}")
    assert code == 200 and json.loads(body)["diff"] == diff
    assert HASH.encode() not in body and json.loads(body)["hashed"] is True
    assert ask("/api/health/not-an-id")[0] == 404


def test_the_home_note_comes_from_the_own_files_only(ws, monkeypatch, capsys):
    monkeypatch.setattr(cc, "orchcall", lambda *a, **k: pytest.fail(f"orch called: {a}"))
    assert checkup.needs_rows(ws) == [] and not (ws / ".orch" / "insights").exists()  # nothing made by asking
    (ws / ".orch" / "insights" / "proposals").mkdir(parents=True)
    assert checkup.needs_rows(ws) == []
    monkeypatch.setattr(cc, "listing", lambda root, light=False: LISTING if light else pytest.fail("not light"))
    [row] = checkup.needs_rows(ws)
    assert row["text"] == "Health check has 2 proposals to look at" and row["source"] == "skills"
    assert row["id"] == row["kind"] == "skills:checkup" and row["since"] == "2026-11-15T08:12:00Z"
    assert cli.main(["--dir", str(ws), "needs", "--json"]) == 0
    assert row in json.loads(capsys.readouterr().out)
    decided = {**LISTING, "proposals": [proposal(status="accepted")]}
    monkeypatch.setattr(cc, "listing", lambda root, light=False: decided)
    assert checkup.needs_rows(ws) == []


def test_the_page_loads_the_card_script(ask):
    assert b"/web/health.js" in ask("/")[1] and b"health-accept" in ask("/web/health.js")[1]
