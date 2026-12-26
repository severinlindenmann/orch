"""ORCH-3032 (Login 1): one session record per signed-in browser, 30 days from its last use and at most 180
days,
listed and signed out per device; `orch login` and `orch login --status` (one line per way in)."""

import json
import time

import pytest

from orch import addons, dashlogin, pagelaunch, pagesession
from orch import home as home_mod
from orch.errors import Refused

DAY = 86400


@pytest.fixture
def tws(tmp_path, monkeypatch):
    acct = tmp_path / "acct"
    ws = acct / ".orch-test" / "ws"
    (ws / ".orch").mkdir(parents=True)
    (acct / ".orch-test" / "home").mkdir()
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(acct / ".orch-test" / "home"))
    monkeypatch.setattr(home_mod, "install_kind", lambda: "test")
    for k in ("ORCH_AGENT", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
        monkeypatch.delenv(k, raising=False)
    from orch import tickets

    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    monkeypatch.setattr(tickets, "_helper_tool", lambda: None)
    return ws


class Clock:
    def __init__(self, monkeypatch):
        self.now = 1_800_000_000
        monkeypatch.setattr(dashlogin, "_now", lambda: self.now)


def _sign_in(ws, port=8420, device="Safari on Mac"):
    s = pagesession.PageSession(ws, "dashboard", port)
    spend = s.launch  # the page server spends the one-time launch token
    cookie = spend(pagelaunch.write_launch_token(ws, "dashboard"), device)
    secret = s.secret_for(cookie)
    return s, {"Cookie": f"orch_page_dashboard_{port}={cookie}", pagesession.PAGE_HEADER: secret}


def test_every_sign_in_gets_its_own_record_and_id(tws):
    s, one = _sign_in(tws)
    _, two = _sign_in(tws, device="Chrome on iPhone")
    assert one["Cookie"] != two["Cookie"] and one[pagesession.PAGE_HEADER] != two[pagesession.PAGE_HEADER]
    assert s.can_act(one, 8420) and s.can_act(two, 8420)
    rows = dashlogin.list_sessions(tws)
    assert {r["device"] for r in rows} == {"Safari on Mac", "Chrome on iPhone"}
    assert {r["door"] for r in rows} == {"link"}
    raw = (home_mod.key_dir(tws) / "dashboard-sessions.json").read_text()
    assert one["Cookie"].split("=", 1)[1] not in raw and one[pagesession.PAGE_HEADER] not in raw
    # the cookie alone may read, never act; another port's name is no session
    assert s.cookie_ok({"Cookie": one["Cookie"]}, 8420)
    assert not s.can_act({"Cookie": one["Cookie"]}, 8420)
    assert not s.can_act(one, 8421)


def test_a_session_lasts_30_days_from_last_use_at_most_180(tws, monkeypatch):
    clock = Clock(monkeypatch)
    s, h = _sign_in(tws)
    for _ in range(6):  # used every 29 days: never asked again ...
        clock.now += 29 * DAY
        assert s.can_act(h, 8420)
    clock.now += 7 * DAY  # ... until 180 days after the sign-in
    assert clock.now - 1_800_000_000 > dashlogin.CAP_DAYS * DAY
    assert not s.can_act(h, 8420)

    _, h2 = _sign_in(tws)
    clock.now += 31 * DAY  # not used for 31 days: ended
    assert not s.can_act(h2, 8420)


def test_a_use_renews_at_most_every_few_minutes(tws, monkeypatch):
    clock = Clock(monkeypatch)
    s, h = _sign_in(tws)
    f = home_mod.key_dir(tws) / "dashboard-sessions.json"
    before = f.read_bytes()
    clock.now += 60
    assert s.can_act(h, 8420) and f.read_bytes() == before  # no write for every request
    clock.now += dashlogin.TOUCH_EVERY
    assert s.can_act(h, 8420)
    assert json.loads(f.read_text())["sessions"][0]["last_used"] == clock.now


def test_sign_out_one_device_or_everywhere(tws):
    s, one = _sign_in(tws)
    _, two = _sign_in(tws, device="Chrome on iPhone")
    sid = next(r["sid"] for r in dashlogin.list_sessions(tws) if r["device"] == "Chrome on iPhone")
    assert dashlogin.logout(tws, sid)
    assert s.can_act(one, 8420) and not s.can_act(two, 8420)
    assert not dashlogin.logout(tws, sid)  # already signed out
    assert dashlogin.end_all(tws) == 1
    assert not s.can_act(one, 8420) and dashlogin.list_sessions(tws) == []


def test_a_restart_keeps_every_record(tws):
    _, h = _sign_in(tws)
    again = pagesession.PageSession(tws, "dashboard", 8420)  # an update or a restart
    assert again.can_act(h, 8420)


def test_an_old_token_login_is_a_record_too_and_ends_with_its_token(tws, monkeypatch):
    """ORCH-3034: no new token login, but one made before Login 4 stays listed until its token ends."""
    from test_dashlogin import legacy_token_session

    s = legacy_token_session(tws, "Anna", days_left=2)
    rows = dashlogin.list_sessions(tws)
    assert [(r["door"], r["device"], r["person"]) for r in rows] == [("token", "Edge on Windows", "Anna")]
    assert dashlogin.session(tws, s["cookie"], s["page"])
    assert (
        dashlogin.session(tws, s["cookie"], s["page"], door="link") is None
    )  # a token cookie is no link one
    later = time.time() + 3 * 86400
    monkeypatch.setattr(dashlogin.time, "time", lambda: later)
    assert dashlogin.list_sessions(tws) == []


def test_device_labels_are_plain():
    mac = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/17.0 Safari/605.1.15"
    edge = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0 Safari/537.36 Edg/120.0"
    assert dashlogin.device_label(mac) == "Safari on Mac"
    assert dashlogin.device_label(edge) == "Edge on Windows"
    assert dashlogin.device_label(None) == "A browser"


# ---- orch login ----------------------------------------------------------------------------------------


def test_login_status_one_line_per_way_in(tws, monkeypatch):
    from orch import cli_status

    assert cli_status.login_lines(tws) == [
        "This computer: run orch login in your own terminal, or click Open dashboard in the orch menu."
    ]
    monkeypatch.setattr(pagelaunch, "remote_base", lambda root, server: "http://ws.office.example:8791")
    lines = cli_status.login_lines(tws)
    assert len(lines) == 2 and lines[1].startswith("Network address: open http://ws.office.example:8791 ")
    assert "Settings > Sign-in" in lines[1]


def test_login_is_refused_for_a_helper_with_the_one_line(tws, monkeypatch):
    from argparse import Namespace

    from orch import cli_status, tickets

    monkeypatch.setattr(tickets, "_helper_tool", lambda: "claude")
    monkeypatch.setattr(pagelaunch, "is_test_workspace", lambda root: False)
    with pytest.raises(Refused, match="Run orch login in your own terminal, or click Open dashboard"):
        cli_status._login(Namespace(status=False, json=False), tws)


def test_login_opens_the_page_with_a_launch_token(tws, monkeypatch, capsys):
    from argparse import Namespace

    from orch import cli_status, services

    opened = []
    monkeypatch.setattr(
        services, "start", lambda root: [{"addon": "dashboard", "url": "http://127.0.0.1:8420"}]
    )
    monkeypatch.setattr(pagelaunch, "open_browser", lambda url: opened.append(url) or True)
    cli_status._login(Namespace(status=False, json=False), tws)
    assert len(opened) == 1 and opened[0].startswith("http://127.0.0.1:8420#launch=")
    assert "signed in" in capsys.readouterr().out


def test_login_with_no_browser_names_the_way_in_from_another_device(tws, monkeypatch):
    """ORCH-3393: in a session without a screen (SSH, a background job) no browser opens. With the dashboard
    on this computer only, `orch login --status` has nothing else to offer, so the refusal names the step
    that lets another device in instead of sending the person to --status in a loop."""
    from argparse import Namespace

    from orch import cli_status, services

    monkeypatch.setattr(
        services, "start", lambda root: [{"addon": "dashboard", "url": "http://127.0.0.1:8420"}]
    )
    monkeypatch.setattr(pagelaunch, "open_browser", lambda url: False)
    with pytest.raises(Refused) as e:
        cli_status._login(Namespace(status=False, json=False), tws)
    assert "orch dashboard remote on --port" in str(e.value) and "only this computer" in str(e.value)
    monkeypatch.setattr(pagelaunch, "remote_base", lambda root, server: "http://ws.office.example:8791")
    with pytest.raises(Refused, match=r"To sign in from another device: orch login --status$"):
        cli_status._login(Namespace(status=False, json=False), tws)


def test_login_without_the_dashboard_says_how_to_turn_it_on(tws, monkeypatch):
    """After a plain orch init, orch login said "See why: orch status", which said orch start, which said
    "Nothing to start": a circle that never named the step."""
    from argparse import Namespace

    from orch import addons, cli_status, services

    monkeypatch.setattr(services, "start", lambda root: [])
    monkeypatch.setattr(addons, "active", lambda root: {})
    with pytest.raises(Refused, match=r"Turn it on: orch addon add dashboard$"):
        cli_status._login(Namespace(status=False, json=False), tws)
    monkeypatch.setattr(addons, "active", lambda root: {"dashboard": {}})
    with pytest.raises(Refused, match="See why: orch status"):  # on, but its page does not run
        cli_status._login(Namespace(status=False, json=False), tws)
