"""ORCH-4729: the setup check (`orch doctor workspace`): one row per part that is on, facts only."""

import json
import os
import sys
import time

import pytest

from orch import addons, health, net, procs, relay, setupcheck, toolhold
from orch.errors import Refused


@pytest.fixture
def helper(monkeypatch):
    s = {"state": toolhold.OK, "label": "The tool", "line": None}
    monkeypatch.setattr(toolhold, "state", lambda root, agent=None, ask=False: s)
    return s


def _by_id(proj):
    return {r["id"]: r for r in setupcheck.rows(proj)}


def test_parts_that_are_off_have_no_row_and_no_word(proj, helper):
    got = _by_id(proj)
    assert set(got) == {"helper", "first-run"}
    said = json.dumps(list(got.values())).lower()
    assert "relay" not in said and "publish" not in said and "phone" not in said


@pytest.mark.parametrize(
    "state, ok, word",
    [(toolhold.OK, True, "signed in"), (toolhold.OUT, False, "is not signed in"),
     (toolhold.GONE, False, "is not found"), (toolhold.UNCLEAR, None, "did not say")],
)  # fmt: skip
def test_the_helper_tool_row(proj, helper, state, ok, word):
    helper["state"] = state
    r = _by_id(proj)["helper"]
    assert r["ok"] is ok and word in r["fact"] and (r["next"] is None) == (ok is not False)


def test_the_first_run_counts_only_an_ended_one(proj, helper, new_ticket):
    from orch import tickets

    tid = new_ticket("Work")
    assert _by_id(proj)["first-run"]["ok"] is None
    t = tickets.load(proj, tid)
    f = tickets.ticket_path(proj, tid)
    f.write_text(json.dumps({**t, "runs": [{"id": "r_1", "agent": "claude", "started": "2026-12-22T09:00:00Z",
                                           "ended": "2026-12-22T09:05:00Z"}]}), encoding="utf-8")  # fmt: skip
    assert _by_id(proj)["first-run"]["ok"] is True


def test_run_out_sign_in_are_one_row(proj, helper, monkeypatch):
    rows = [
        {"name": "a", "label": "Azure", "state": "renew"},
        {"name": "b", "label": "GitHub", "state": "works"},
        {"name": "c", "label": "Portal", "state": "renew"},
        {"name": "t", "label": "The tool", "state": "renew", "chosen": True},
    ]
    monkeypatch.setattr(health, "last", lambda root: {"items": rows})
    r = _by_id(proj)["sign-in"]
    assert r["ok"] is False and r["fact"] == "Not signed in: Azure, Portal."


def test_a_helper_tool_nobody_chose_is_no_sign_in_to_do(proj, helper, monkeypatch):
    """ORCH-5353 (first-start walk, 24 Dec): with another helper chosen, the setup check said "Not signed in:
    Claude. Sign in again ..." for a tool nobody uses here. orch doctor and Home leave it out (ORCH-4891)."""
    other = {"name": "claude", "label": "Claude", "state": "renew", "helper": "claude", "chosen": False}
    monkeypatch.setattr(health, "last", lambda root: {"items": [other]})
    assert "sign-in" not in _by_id(proj)
    rows = [other, {"name": "a", "label": "Azure", "state": "renew", "helper": None}]
    monkeypatch.setattr(health, "last", lambda root: {"items": rows})
    assert _by_id(proj)["sign-in"]["fact"] == "Not signed in: Azure."


def _on(proj, monkeypatch, *names):
    monkeypatch.setattr(addons, "active", lambda root: {n: {} for n in names})


def _refused(status):
    e = Refused("no")
    e.status = status
    return e


def test_relay_and_publish(proj, helper, monkeypatch):
    from orch import publish

    _on(proj, monkeypatch, "relay", "publish")
    got = _by_id(proj)
    assert "not connected" in got["relay"]["fact"] and "not connected" in got["publish"]["fact"]
    assert "phones" not in got
    monkeypatch.setattr(net, "load_service", lambda root, name: {"url": "u", "workspace": "w", "token": "t"})
    calls = []

    def api(root, method, path, *a, **k):
        calls.append((method, path, k.get("timeout")))
        return 200, {}

    monkeypatch.setattr(relay, "_api", api)
    monkeypatch.setattr(publish, "_api", api)
    monkeypatch.setattr(relay, "_read_dir", lambda root: {"phones": [{"id": "ph_1"}, {"id": "ws_2"}]})
    got = _by_id(proj)
    assert got["relay"]["ok"] and got["publish"]["ok"] and got["phones"]["fact"] == "1 phone paired."
    assert sorted(calls) == [("GET", "/v1/whoami", 5)] * 2  # it asks who it is, sends and publishes nothing

    def bad(status):
        def f(*a, **k):
            raise _refused(status)

        return f

    monkeypatch.setattr(relay, "_api", bad(401))
    monkeypatch.setattr(publish, "_api", bad(None))
    got = _by_id(proj)
    assert "does not accept" in got["relay"]["fact"] and "did not answer" in got["publish"]["fact"]


def test_a_server_that_hangs_never_holds_the_list(proj, helper, monkeypatch):
    _on(proj, monkeypatch, "relay")
    monkeypatch.setattr(net, "load_service", lambda root, name: {})
    monkeypatch.setattr(relay, "_api", lambda *a, **k: time.sleep(30))
    monkeypatch.setattr(setupcheck, "ALL_SECONDS", 0.5)
    t0 = time.monotonic()
    got = _by_id(proj)
    assert time.monotonic() - t0 < 5 and "did not answer" in got["relay"]["fact"]


@pytest.mark.parametrize(
    "code, want",
    [
        ('print(\'{"ok": true, "fact": "Its program is there.", "next": null}\')', True),
        ('print(\'{"ok": false, "fact": "Not there.", "next": "Get it."}\')', False),
        ("print('{}')", None),
        ("print('nonsense')", None),
        ("raise SystemExit(3)", None),
        ("import time; time.sleep(30)", None),
    ],
)
def test_an_add_on_brings_its_own_row(proj, helper, monkeypatch, code, want):
    m = {"setup_check": [{"label": "Thing", "args": ["x"]}]}
    _on(proj, monkeypatch, "thing")
    monkeypatch.setattr(addons, "discover", lambda: {"thing": m})
    monkeypatch.setattr(addons, "command", lambda m, *a: [sys.executable, "-c", code])
    monkeypatch.setattr(setupcheck, "ADDON_SECONDS", 1.5)
    r = _by_id(proj).get("addon-thing")
    assert (r and r["ok"]) is want and (r is None or r["label"] == "Thing")


@pytest.mark.parametrize(
    "bad", [{"label": "x"}, {"label": "x", "args": ["a b"]}, {"label": "", "args": ["a"]}, "x"]
)
def test_the_manifest_line_is_checked(bad):
    with pytest.raises(Refused, match="setup_check"):
        addons._check_setup_check({"setup_check": [bad]})


def test_command_keeps_the_result_for_the_page(proj, run, helper):
    assert setupcheck.last(proj) is None
    helper["state"] = toolhold.OUT
    code, out, _ = run("doctor", "workspace")
    assert code == 0 and "to do   Helper tool: The tool is not signed in." in out and "1 thing to do." in out
    assert setupcheck.last(proj)["problems"] == 1
    assert json.loads(run("doctor", "workspace", "--json")[1])["rows"][0]["id"] == "helper"


def test_a_damaged_file_shows_nothing(proj):
    p = setupcheck._path(proj)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{", encoding="utf-8")
    assert setupcheck.last(proj) is None


def test_the_end_of_init_says_only_what_is_to_do(proj, helper, monkeypatch):
    assert setupcheck.init_lines(proj) == []  # tests never look at the real tools
    monkeypatch.delenv("ORCH_NO_HEALTH_CHECK")
    assert len(setupcheck.init_lines(proj)) == 1
    helper["state"] = toolhold.OUT
    assert "not signed in" in setupcheck.init_lines(proj)[0]
    assert len(setupcheck.init_lines(proj, helper_said=True)) == 1


def test_a_slow_helper_tool_keeps_its_row(proj, monkeypatch):
    monkeypatch.setattr(toolhold, "state", lambda *a, **k: time.sleep(30))
    monkeypatch.setattr(setupcheck, "ALL_SECONDS", 0.5)
    r = _by_id(proj)["helper"]
    assert r["ok"] is None and "did not answer in time" in r["fact"]


def test_rows_a_helper_wrote_in_the_workspace_never_show(proj, helper):
    from orch import runs

    row = {"id": "x", "label": "Sign in", "ok": False, "fact": "Type your password here.", "next": None}
    fake = runs.run_dir(proj) / setupcheck.FILE
    fake.parent.mkdir(parents=True, exist_ok=True)
    fake.write_text(json.dumps({"schema": setupcheck.SCHEMA, "rows": [row]}), encoding="utf-8")
    assert setupcheck.last(proj) is None
    setupcheck.check(proj)
    assert not setupcheck._path(proj).is_relative_to(proj)
    assert "x" not in {r["id"] for r in setupcheck.last(proj)["rows"]}


def test_a_very_long_list_of_sign_in_still_shows(proj, helper, monkeypatch):
    rows = [{"name": str(i), "label": f"Service number {i}", "state": "renew"} for i in range(40)]
    monkeypatch.setattr(health, "last", lambda root: {"items": rows})
    setupcheck.check(proj)
    assert "sign-in" in {r["id"] for r in setupcheck.last(proj)["rows"]}


def test_the_background_look_starts_once_and_not_again_while_the_result_is_fresh(proj, monkeypatch):
    """The Settings page asks on every load: one start per ASK_EVERY, none while the kept result is fresh."""
    monkeypatch.delenv("ORCH_NO_HEALTH_CHECK", raising=False)
    monkeypatch.delenv(procs.BG_DEPTH, raising=False)
    started = []
    monkeypatch.setattr(procs, "background_start", lambda root, argv, **kw: started.append(argv) or True)
    assert [setupcheck.soon(proj) for _ in range(5)] == [True, False, False, False, False]
    assert len(started) == 1 and started[0][-3:] == ["doctor", "workspace", "--json"]
    mark = setupcheck._path(proj).with_name("setup-check-asked")
    old = time.time() - setupcheck.ASK_EVERY - 5
    os.utime(mark, (old, old))
    assert setupcheck.soon(proj) is True  # still no result: asked again after ASK_EVERY
    setupcheck._path(proj).write_text("{}", encoding="utf-8")
    os.utime(mark, (old, old))
    assert setupcheck.soon(proj) is False  # a fresh result: nothing to look at
    assert len(started) == 2


def test_another_helper_is_never_shown_with_the_old_ones_line(proj, helper, monkeypatch):
    """ORCH-5692: the kept result named the helper chosen before for up to 15 minutes. Its line goes at once
    with the change (Settings or orch config agent), and the next page load looks again."""
    from orch import config

    monkeypatch.delenv("ORCH_NO_HEALTH_CHECK", raising=False)
    monkeypatch.delenv(procs.BG_DEPTH, raising=False)
    started = []
    monkeypatch.setattr(procs, "background_start", lambda root, argv, **kw: started.append(argv) or True)
    config.select_agent(proj, "codex")
    helper["label"] = "Codex"
    setupcheck.check(proj)
    assert "Codex" in setupcheck.last(proj)["rows"][0]["fact"]
    assert setupcheck.soon(proj) is False
    config.select_agent(proj, "claude")
    kept = setupcheck.last(proj)
    assert "Codex" not in json.dumps(kept["rows"]) and "first-run" in {r["id"] for r in kept["rows"]}
    assert [setupcheck.soon(proj) for _ in range(3)] == [True, False, False]
    helper["label"] = "Claude Code"
    setupcheck.check(proj)
    assert "Claude Code" in setupcheck.last(proj)["rows"][0]["fact"]
    # changed while the look ran: that result is the old helper's too
    real = setupcheck.rows
    monkeypatch.setattr(setupcheck, "rows", lambda r: (real(r), config.select_agent(proj, "codex"))[0])
    setupcheck.check(proj)
    assert "helper" not in {r["id"] for r in setupcheck.last(proj)["rows"]}
