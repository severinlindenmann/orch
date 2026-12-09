"""ORCH-3542 (owner picks D1 + S3): the phones' Start tab. What the person pinned in Publish goes to the
relay (`PUT /v1/me/pins`) after every pin or unpin and on every relay connect; nothing while the relay is
off; a failed send never fails the pin."""

import datetime as dt

import pytest

from orch import net, phone_pins, publish
from orch.errors import Refused

PUB = "https://pub.example"
KEY = "Kk0123456789abcdefghijklmnopqrstuvwxyzABCDE"


def iso(days: float) -> str:
    return (dt.datetime.now(dt.UTC) + dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def ws(tmp_path):
    sec = net.secrets_dir(tmp_path)
    net.write_json(sec / "publish.json", {"url": PUB, "workspace": "ws_reports001", "token": "opn_x"}, True)
    net.write_json(publish._keys_path(tmp_path), {"f_q3rep01": KEY, "f_gone001": KEY}, True)
    net.write_json(publish._names_path(tmp_path), {"f_q3rep01": "Q3 report.pdf"}, True)
    net.write_json(
        publish._ledger_path(tmp_path),
        {
            "files": {"f_q3rep01": {"name": "Q3 report.pdf"}, "f_gone001": {"expires_at": iso(-1)}},
            "apps": [{"name": "board", "url": f"{PUB}/a/board", "reach": "private"}],
        },
        True,
    )
    return tmp_path


def relay_on(root):
    net.write_json(
        net.secrets_dir(root) / "relay.json",
        {"url": "https://relay.example", "workspace": "ws_reports001", "token": "orn_x"},
        True,
    )


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def fake(method, url, headers=None, body=None, **k):
        seen.append((method, url, body))
        return 200, {"items": body["items"] if body else []}

    monkeypatch.setattr(net, "call_json", fake)
    return seen


def test_pins_carry_the_file_key_and_the_app_address(ws, calls):
    relay_on(ws)
    publish.pin(ws, "board")
    publish.pin(ws, "f_q3rep01")
    method, url, body = calls[-1]
    assert (method, url) == ("PUT", "https://relay.example/v1/me/pins")
    assert body == {
        "items": [
            {"kind": "app", "title": "board", "url": f"{PUB}/a/board"},
            {"kind": "file", "title": "Q3 report.pdf", "url": f"{PUB}/f/f_q3rep01#k={KEY}"},
        ]
    }
    publish.pin(ws, "f_q3rep01", False)
    assert calls[-1][2] == {"items": [{"kind": "app", "title": "board", "url": f"{PUB}/a/board"}]}


def test_ended_unknown_and_tokened_pins_are_left_out(ws, calls):
    relay_on(ws)
    publish.pin(ws, "f_gone001")  # ended
    publish.pin(ws, "f_nokey01")  # no key on this computer: it would not open
    publish.pin(ws, "nosuchapp")  # not in the record
    assert calls[-1][2] == {"items": []}
    led = net.read_json(publish._ledger_path(ws), {})
    led["apps"][0]["url"] = f"{PUB}/a/board/?token=apv_abc"
    net.write_json(publish._ledger_path(ws), led, True)
    publish.pin(ws, "board")
    assert calls[-1][2]["items"] == [{"kind": "app", "title": "board", "url": f"{PUB}/a/board/"}], (
        "a view token never goes out on this path (A1 does that): query and fragment are dropped"
    )
    led["apps"][0]["url"] = "http://192.168.1.10/a/board"  # the relay would refuse the whole list
    net.write_json(publish._ledger_path(ws), led, True)
    phone_pins.push(ws)
    assert calls[-1][2] == {"items": []}


def test_a_secret_looking_file_name_is_not_sent(ws, calls, monkeypatch):
    relay_on(ws)
    monkeypatch.setattr(
        phone_pins, "_title", lambda t, fb, r: fb if "sk_live" in str(t) else str(t)
    )  # the scanner itself is tested elsewhere; here: its verdict is used
    net.write_json(publish._names_path(ws), {"f_q3rep01": "sk_live_51Habc.txt"}, True)
    publish.pin(ws, "f_q3rep01")
    assert calls[-1][2]["items"][0]["title"] == "Shared file"


def test_real_scanner_keeps_a_plain_name(ws):
    assert phone_pins._title("  Q3   report.pdf ", "Shared file", ws) == "Q3 report.pdf"
    assert phone_pins._title("", "Shared file", ws) == "Shared file"
    assert phone_pins._title("a\x00b\x7fc\u200bd", "Shared file", ws) == "a b c d"


def test_nothing_is_sent_while_the_relay_is_off(ws, calls):
    publish.pin(ws, "board")
    assert calls == []
    assert phone_pins.push(ws) is False


def test_a_failed_send_never_fails_the_pin(ws, monkeypatch):
    relay_on(ws)

    def down(*a, **k):
        raise Refused("relay down")

    monkeypatch.setattr(net, "call_json", down)
    r = publish.pin(ws, "board")
    assert r["changed"] and r["pinned"]
    assert net.read_json(phone_pins._state_path(ws), {}) == {"relay": "not yet sent"}


def test_a_delete_that_unpins_sends_the_new_list(ws, calls):
    relay_on(ws)
    publish.pin(ws, "board")
    publish._unpin_gone(ws, "app", "board")
    assert calls[-1][2] == {"items": []}


def test_relay_connect_sends_the_pins(ws, calls, monkeypatch):
    publish.pin(ws, "board")
    assert calls == []
    monkeypatch.setattr("orch.skillrender.refresh_skills", lambda *a, **k: None)
    monkeypatch.setattr("orch.look.on_connect", lambda *a, **k: None)
    monkeypatch.setattr("orch.skills.ensure_gitignore", lambda *a, **k: None)
    (ws / ".agents" / "skills" / "orch").mkdir(parents=True)
    net.connect_service(ws, "relay", "orch-relay", "https://relay.example", "ws_reports001", "orn_x", "orn_")
    assert calls[-1][:2] == ("PUT", "https://relay.example/v1/me/pins")
    assert calls[-1][2]["items"][0]["title"] == "board"
