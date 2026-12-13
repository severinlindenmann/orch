"""ORCH-3034 (Login 4): login tokens (ORCH-1035) and the profile picker are retired. No token makes a session
any more and no browser picks a profile; a token session made before the update keeps acting as the profile it
picked until its token ends, then the tokens file is removed (the migration). Only hashes are on disk."""

import hashlib
import json
import secrets
import time

import pytest

from orch import addons, dashlogin
from orch import home as home_mod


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
    return ws


def _files(ws):
    d = home_mod.key_dir(ws)
    return d / "dashboard-tokens.json", d / "dashboard-sessions.json"


def _sha(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def legacy_token_session(ws, person="Anna", days_left=10, revoked=False) -> dict:
    """What an install before Login 4 left in the key folder after `orch dashboard token new`, a token login
    and a picked profile (person None: no profile picked yet). Returns {sid, cookie, page, tid}."""
    tokens_file, sessions_file = _files(ws)
    now = int(time.time())
    tid = secrets.token_hex(4)
    token = f"odt_{tid}_{secrets.token_urlsafe(32)}"
    tokens = json.loads(tokens_file.read_text())["tokens"] if tokens_file.exists() else []
    tokens.append(
        {
            "id": tid,
            "label": "",
            "sha256": _sha(token),
            "created": now - 86400,
            "expires": now + days_left * 86400,
            "revoked": revoked,
        }
    )
    home_mod._write_private(tokens_file, json.dumps({"tokens": tokens}))
    sid = secrets.token_hex(8)
    cookie, page = f"{sid}.{secrets.token_urlsafe(32)}", secrets.token_urlsafe(32)
    sessions = json.loads(sessions_file.read_text())["sessions"] if sessions_file.exists() else []
    sessions.append(
        {
            "sid": sid,
            "door": "token",
            "cookie_sha256": _sha(cookie),
            "page_sha256": _sha(page),
            "token": tid,
            "created": now - 86400,
            "last_used": now - 86400,
            "expires": now + days_left * 86400,
            "device": "Edge on Windows",
            "person": person,
        }
    )
    home_mod._write_private(sessions_file, json.dumps({"sessions": sessions}))
    return {"sid": sid, "cookie": cookie, "page": page, "tid": tid, "token": token}


def test_no_token_can_be_made_or_spent_and_no_profile_picked():
    for gone in ("new_token", "list_tokens", "revoke_token", "login", "set_person", "TOKEN_DAYS"):
        assert not hasattr(dashlogin, gone), gone


def test_a_token_session_with_a_picked_profile_keeps_working_until_its_token_ends(tws, monkeypatch):
    s = legacy_token_session(tws, "Anna", days_left=5)
    got = dashlogin.session(tws, s["cookie"], s["page"])
    assert got and got["door"] == "token" and got["person"] == "Anna"
    assert [r["door"] for r in dashlogin.list_sessions(tws)] == ["token"]  # Settings > Sign-in shows it
    # the cookie alone reads, never acts; a wrong page key or cookie is no session
    assert dashlogin.session(tws, s["cookie"], need_page=False)
    assert dashlogin.session(tws, s["cookie"]) is None
    assert dashlogin.session(tws, s["cookie"], s["page"] + "x") is None
    later = time.time() + 6 * 86400
    monkeypatch.setattr(dashlogin.time, "time", lambda: later)
    assert dashlogin.session(tws, s["cookie"], s["page"]) is None
    assert dashlogin.list_sessions(tws) == []


def test_a_token_session_without_a_profile_is_no_session(tws):
    s = legacy_token_session(tws, person=None)
    assert dashlogin.session(tws, s["cookie"], s["page"]) is None
    assert dashlogin.session(tws, s["cookie"], need_page=False) is None
    assert dashlogin.alive(tws, s["sid"]) is None


def test_a_revoked_token_ends_its_session(tws):
    s = legacy_token_session(tws, revoked=True)
    assert dashlogin.session(tws, s["cookie"], s["page"]) is None


def test_sign_out_ends_a_token_session(tws):
    s = legacy_token_session(tws)
    assert dashlogin.logout(tws, s["sid"])
    assert dashlogin.session(tws, s["cookie"], s["page"]) is None


def test_the_tokens_file_stays_while_a_token_session_is_left_then_goes(tws, monkeypatch):
    s = legacy_token_session(tws, days_left=3)
    link = dashlogin.open_link_session(tws, "Safari on Mac")
    tokens_file, sessions_file = _files(tws)
    assert not dashlogin.retire_tokens(tws) and tokens_file.exists()  # Anna is still signed in
    later = time.time() + 4 * 86400
    monkeypatch.setattr(dashlogin.time, "time", lambda: later)
    assert dashlogin.retire_tokens(tws)
    assert not tokens_file.exists()
    left = json.loads(sessions_file.read_text())["sessions"]
    assert [r["door"] for r in left] == ["link"] and left[0]["sid"] == link["sid"]  # other sessions untouched
    assert dashlogin.session(tws, s["cookie"], s["page"]) is None
    assert not dashlogin.retire_tokens(tws)  # nothing to do twice


def test_retiring_with_no_tokens_file_changes_nothing(tws):
    link = dashlogin.open_link_session(tws)
    assert not dashlogin.retire_tokens(tws)
    assert dashlogin.alive(tws, link["sid"])


def test_a_broken_sessions_file_logs_nobody_in(tws):
    s = dashlogin.open_link_session(tws)
    _, sessions_file = _files(tws)
    sessions_file.write_text("{not json")
    assert dashlogin.session(tws, s["cookie"], s["page"], door="link") is None


def test_sessions_are_pruned(tws):
    for _ in range(dashlogin.MAX_SESSIONS + 5):
        dashlogin.open_link_session(tws)
    _, sessions_file = _files(tws)
    assert len(json.loads(sessions_file.read_text())["sessions"]) == dashlogin.MAX_SESSIONS


def _clock(monkeypatch, t):
    monkeypatch.setattr(dashlogin.time, "time", lambda: t)


def test_a_full_list_drops_the_browser_unused_longest_not_the_first_signed_in(tws, monkeypatch):
    """ORCH-3715: a phone signed in first and used every day stays when another computer opens the dashboard
    MAX_SESSIONS times; the browser unused longest goes instead."""
    t0 = int(time.time())
    _clock(monkeypatch, t0)
    phone = dashlogin.open_link_session(tws, "Safari on iPhone")
    idle = dashlogin.open_link_session(tws, "Firefox on Linux")
    t = t0 + 10
    for _ in range(dashlogin.MAX_SESSIONS + 5):
        t += 2 * dashlogin.TOUCH_EVERY
        _clock(monkeypatch, t)
        dashlogin.open_link_session(tws, "Chrome on Mac")
        assert dashlogin.session(tws, phone["cookie"], phone["page"], door="link")  # used every day
    _, sessions_file = _files(tws)
    assert len(json.loads(sessions_file.read_text())["sessions"]) == dashlogin.MAX_SESSIONS
    assert dashlogin.session(tws, phone["cookie"], phone["page"], door="link")
    assert dashlogin.alive(tws, idle["sid"]) is None


def test_a_signed_in_browser_that_opens_the_dashboard_again_keeps_its_one_row(tws):
    first = dashlogin.open_link_session(tws, "Chrome on Mac")
    cookie = first["cookie"]
    for _ in range(dashlogin.MAX_SESSIONS + 5):
        again = dashlogin.open_link_session(tws, "Chrome on Mac", cookie)
        assert again["sid"] == first["sid"] and again["cookie"] != cookie  # a new secret: no fixation
        cookie = again["cookie"]
    assert len(dashlogin.list_sessions(tws)) == 1
    assert dashlogin.session(tws, again["cookie"], again["page"], door="link")
    assert dashlogin.session(tws, first["cookie"], again["page"], door="link") is None
    assert dashlogin.session(tws, again["cookie"], first["page"], door="link") is None


def test_an_ended_or_forged_cookie_gets_a_new_session(tws):
    first = dashlogin.open_link_session(tws)
    forged = first["sid"] + "." + secrets.token_urlsafe(32)
    other = dashlogin.open_link_session(tws, "", forged)
    assert other["sid"] != first["sid"]
    assert dashlogin.session(tws, first["cookie"], first["page"], door="link")  # untouched
    assert dashlogin.logout(tws, first["sid"])
    after = dashlogin.open_link_session(tws, "", first["cookie"])
    assert after["sid"] != first["sid"] and after["cookie"] != first["cookie"]
    for junk in (None, 5, "nodot", "x" * 300, "BAD!." + "a"):
        assert dashlogin.open_link_session(tws, "", junk)["sid"] not in (first["sid"], other["sid"])


def test_cookie_name_is_per_workspace_not_per_port(tws):
    home_mod.key_dir(tws)
    name = dashlogin.cookie_name(tws)
    assert name.startswith("orch_dash_") and name.replace("_", "").isalnum()


def test_the_secret_scan_still_finds_an_old_login_token(tws):
    from orch import secretscan

    token = legacy_token_session(tws)["token"]
    assert secretscan.find(f"here is the token {token} for you", strict=False)


def test_a_request_checks_only_its_own_session(tws, monkeypatch):
    """ORCH-3724: a request used to check every stored session (each password session re-reads the people
    file, a relay session may ask the relay); now only its own sid is looked at."""
    s = legacy_token_session(tws, "Anna")
    others = [legacy_token_session(tws, "Bo") for _ in range(3)]
    checked = []
    real = dashlogin._door
    monkeypatch.setattr(dashlogin, "_door", lambda x: checked.append(x.get("sid")) or real(x))
    assert dashlogin.session(tws, s["cookie"], s["page"])
    assert dashlogin.alive(tws, s["sid"])
    assert not {o["sid"] for o in others} & set(checked)


def test_sign_out_everywhere_ends_sessions_even_when_the_insights_note_fails(tws, monkeypatch):
    """ORCH-3724: end_all wrote the Insights end note first; a failed write left every browser signed in."""
    from orch import pagesession

    s = legacy_token_session(tws)

    def boom(root):
        raise OSError("disk full")

    monkeypatch.setattr(pagesession, "end_insights_session", boom)
    with pytest.raises(OSError):
        dashlogin.end_all(tws)
    assert dashlogin.session(tws, s["cookie"], s["page"]) is None
