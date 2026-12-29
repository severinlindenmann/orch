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


def test_a_plain_link_is_pinned_without_a_key(ws, calls):
    """ORCH-5069."""
    relay_on(ws)
    publish._remember(ws, "f_plain01", name="Buch 1.pdf", raw=True, expires_at=iso(1))
    publish.pin(ws, "f_plain01")
    url = f"{PUB}/d/f_plain01/Buch%201.pdf"
    assert calls[-1][2] == {"items": [{"kind": "file", "title": "Buch 1.pdf", "url": url}]}


def test_ended_unknown_and_tokened_pins_are_left_out(ws, calls):
    relay_on(ws)
    publish.pin(ws, "f_gone001")  # ended
    publish.pin(ws, "f_nokey01")  # no key on this computer: it would not open
    publish.pin(ws, "nosuchapp")  # not in the record
    assert calls[-1][2] == {"items": []}, "a pin was made: the (empty) list goes out, fail closed"
    led = net.read_json(publish._ledger_path(ws), {})
    led["apps"][0]["url"] = f"{PUB}/a/board/?token=apv_abc"
    net.write_json(publish._ledger_path(ws), led, True)
    publish.pin(ws, "board")
    assert calls[-1][2]["items"] == [{"kind": "app", "title": "board", "url": f"{PUB}/a/board/"}], (
        "a token in the address never goes out (only a saved one): query and fragment dropped"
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
    assert net.read_json(phone_pins._state_path(ws), {})["relay"] == "not yet sent"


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


# ORCH-3973 (report r-1211-1443-publish): pins made before the update that brought the Start tab never
# reached the phone, because the list went out only on a pin change or a relay connect.


def test_pins_made_before_the_update_go_out_on_the_next_inbox_pull(ws, calls):
    net.write_json(publish._pins_path(ws), {"pins": [{"kind": "app", "id": "board", "at": iso(-3)}]}, True)
    relay_on(ws)  # an older orch: pins on disk, no pins-push.json
    assert phone_pins.sync(ws) is True
    assert calls[-1][:2] == ("PUT", "https://relay.example/v1/me/pins")
    assert calls[-1][2]["items"][0]["title"] == "board"
    n = len(calls)
    assert phone_pins.sync(ws) is None, "an unchanged list is not sent again"
    assert len(calls) == n


def test_an_old_state_without_hash_is_sent_once_more(ws, calls):
    relay_on(ws)
    publish.pin(ws, "board")
    net.write_json(phone_pins._state_path(ws), {"relay": "sent"})  # written by the first version
    n = len(calls)
    assert phone_pins.sync(ws) is True and len(calls) == n + 1


def test_a_changed_list_goes_out_without_a_pin_change(ws, calls):
    relay_on(ws)
    publish.pin(ws, "board")
    led = net.read_json(publish._ledger_path(ws), {})
    led["apps"][0]["expires_at"] = iso(-1)  # the app ended: the phone should drop its tile
    net.write_json(publish._ledger_path(ws), led, True)
    assert phone_pins.sync(ws) is True
    assert calls[-1][2] == {"items": []}


def test_a_failed_send_is_logged_and_tried_again_later(ws, calls, monkeypatch):
    relay_on(ws)
    net.write_json(publish._pins_path(ws), {"pins": [{"kind": "app", "id": "board", "at": iso(-3)}]}, True)
    logged = []
    monkeypatch.setattr(
        "orch.relay.log_send_failure", lambda root, what, why: logged.append((what, str(why)))
    )

    def down(*a, **k):
        raise Refused("relay down")

    monkeypatch.setattr(net, "call_json", down)
    assert phone_pins.sync(ws) is False
    assert logged == [("pins to the phones", "relay down")]
    assert phone_pins.sync(ws) is None, "it waits before the next try"
    assert len(logged) == 1
    state = net.read_json(phone_pins._state_path(ws), {})
    state["tried"] -= phone_pins.RETRY_S + 1
    net.write_json(phone_pins._state_path(ws), state)
    phone_pins._tried.clear()
    assert phone_pins.sync(ws) is False, "the relay is still down: tried again"
    assert len(logged) == 1, "only the first failure of a streak is logged"
    state = net.read_json(phone_pins._state_path(ws), {})
    state["tried"] -= phone_pins.RETRY_S + 1
    net.write_json(phone_pins._state_path(ws), state)
    phone_pins._tried.clear()
    seen = []
    monkeypatch.setattr(net, "call_json", lambda m, u, h=None, b=None, **k: seen.append(b) or (200, {}))
    assert phone_pins.sync(ws) is True
    assert seen[-1]["items"][0]["title"] == "board"


def test_sync_does_nothing_while_the_relay_is_off(ws, calls):
    net.write_json(publish._pins_path(ws), {"pins": [{"kind": "app", "id": "board", "at": iso(-3)}]}, True)
    assert phone_pins.sync(ws) is None and calls == []


def test_the_inbox_pull_runs_the_pin_sync(ws, monkeypatch):
    from orch import relay

    ran = []
    monkeypatch.setattr(phone_pins, "sync", lambda root: ran.append(root))
    for name in ("sync_loads", "sync_open", "sync", "sync_light", "sync_reviews", "sync_cards"):
        monkeypatch.setattr(f"orch.phone_view.{name}", lambda *a, **k: None)
    for name in ("sync_closed", "send_working", "send_sorted"):
        monkeypatch.setattr(relay, name, lambda *a, **k: None)
    monkeypatch.setattr("orch.chatstate.sync", lambda *a, **k: None)
    monkeypatch.setattr("orch.commands.sync", lambda *a, **k: None)
    relay.sync_phone_views(ws)
    assert ran == [ws]


def test_a_list_that_cannot_be_read_is_not_sent(ws, calls, monkeypatch):
    relay_on(ws)

    def broken(root):
        raise ValueError("odd file")

    monkeypatch.setattr(phone_pins, "items", broken)
    assert phone_pins.push(ws) is False
    assert phone_pins.sync(ws) is None
    assert calls == [], "an empty list would clear every tile on the phones"


def test_without_a_state_file_it_still_waits_after_a_failure(ws, monkeypatch):
    net.write_json(publish._pins_path(ws), {"pins": [{"kind": "app", "id": "board", "at": iso(-3)}]}, True)
    relay_on(ws)
    tries = []

    def down(*a, **k):
        tries.append(1)
        raise Refused("relay down")

    monkeypatch.setattr(net, "call_json", down)
    monkeypatch.setattr(phone_pins, "_state_path", lambda root: root / "no-such-dir" / "x" / "pins-push.json")
    monkeypatch.setattr(net, "write_json", lambda *a, **k: (_ for _ in ()).throw(OSError("read-only")))
    phone_pins._tried.clear()
    assert phone_pins.sync(ws) is False
    assert phone_pins.sync(ws) is None and len(tries) == 1


def test_nothing_pinned_and_nothing_sent_sends_nothing(ws, calls):
    relay_on(ws)  # a workspace that never pinned: no empty list on every inbox pull, no failure lines
    assert phone_pins.sync(ws) is None and calls == []
    net.write_json(publish._pins_path(ws), {"pins": [{"kind": "app", "id": "board", "at": iso(-3)}]}, True)
    assert phone_pins.sync(ws) is True
    net.write_json(publish._pins_path(ws), {"pins": []}, True)
    assert phone_pins.sync(ws) is True and calls[-1][2]["items"] == [], "an unpin after a send still clears"


def test_a_lost_state_still_clears_the_last_unpin(ws, calls):
    net.write_json(publish._pins_path(ws), {"pins": []}, True)  # pinned once; the state file is gone
    relay_on(ws)
    assert phone_pins.sync(ws) is True and calls[-1][2] == {"items": []}


TOK = "apv_" + "Ab12" * 6


def save_token(root, name="board", tok=TOK):
    net.write_json(net.secrets_dir(root) / "apps" / "view-tokens.json", {name: tok}, True)


def test_app_pin_carries_its_saved_view_token(ws, calls):
    """ORCH-4420: a pinned private app opens from the phone's Start tab, as own-phone links do (A1)."""
    relay_on(ws)
    save_token(ws)
    led = net.read_json(publish._ledger_path(ws), {})
    led["apps"][0].pop("reach")  # on the publish server's own address
    net.write_json(publish._ledger_path(ws), led, True)
    publish.pin(ws, "board")
    assert calls[-1][2]["items"] == [{"kind": "app", "title": "board", "url": f"{PUB}/a/board/?token={TOK}"}]


def test_private_network_app_pin_carries_its_token_on_its_own_address(ws, calls):
    relay_on(ws)
    save_token(ws)
    led = net.read_json(publish._ledger_path(ws), {})
    led["apps"][0]["url"] = "https://publish.internal.example/a/board"
    net.write_json(publish._ledger_path(ws), led, True)
    publish.pin(ws, "board")
    assert calls[-1][2]["items"][0]["url"] == f"https://publish.internal.example/a/board/?token={TOK}"


def test_only_the_saved_token_of_that_app_goes_out(ws, calls):
    relay_on(ws)
    save_token(ws, "other")  # a token of another app is never put on this one
    led = net.read_json(publish._ledger_path(ws), {})
    led["apps"][0]["url"] = f"{PUB}/a/board/?token=apv_fromtheaddress0000"
    net.write_json(publish._ledger_path(ws), led, True)
    publish.pin(ws, "board")
    assert calls[-1][2]["items"][0]["url"] == f"{PUB}/a/board/"
    save_token(ws)  # the token in the address is replaced by the saved one, never kept
    phone_pins.push(ws)
    assert calls[-1][2]["items"][0]["url"] == f"{PUB}/a/board/?token={TOK}"
    led["apps"][0]["url"] = "https://elsewhere.example/a/board"  # not this workspace's publish server
    led["apps"][0].pop("reach")  # (a private-network app's own address is, A1)
    net.write_json(publish._ledger_path(ws), led, True)
    save_token(ws)
    phone_pins.push(ws)
    assert calls[-1][2]["items"][0]["url"] == "https://elsewhere.example/a/board"


def test_a_renewed_token_is_sent_again_on_sync(ws, calls):
    relay_on(ws)
    save_token(ws)
    publish.pin(ws, "board")
    n = len(calls)
    assert phone_pins.sync(ws) is None, "nothing changed: nothing sent"
    new = "apv_" + "Zz98" * 6
    save_token(ws, tok=new)
    phone_pins.sync(ws)
    assert len(calls) == n + 1 and new in calls[-1][2]["items"][0]["url"]


def test_a_token_that_would_pass_the_relay_limit_is_left_off(ws, monkeypatch):
    save_token(ws)
    monkeypatch.setattr(phone_pins, "URL_MAX", len(f"{PUB}/a/board/?token={TOK}") - 1)
    origins = phone_pins._app_origins(ws)
    assert phone_pins._app_url(f"{PUB}/a/board/", origins) == f"{PUB}/a/board/"
