"""This Mac, the workspace side (ORCH-4452): key check, sealed and signed requests, signed answers onto the
ticket, the rules of this side. The relay is a small fake in memory with the routes of relay-api.md "A person's
Mac"; the Mac is tests/mac_testmac.py."""

import hashlib
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from mac_testmac import PNG, TestMac
from orch import msgsig

from orch_personal import api, cli, mac, store
from orch_personal import maccrypto as mc

WS = "ws_pilatus001"


class FakeRelay:
    def __init__(self):
        self.mac: TestMac | None = None
        self.on = False
        self.ws_seal = None
        self.requests: dict[str, dict] = {}
        self.blobs: dict[str, bytes] = {}
        self.results: list[dict] = []
        self.ticked = True
        self.offline = False  # no answer at all
        self.posts = []

    def call(self, root, method, path, body=None, timeout=60):
        if self.offline:
            e = mac.Refused("The relay can't be reached right now.")
            e.status = None
            raise e
        if (method, path) == ("PUT", "/v1/mac/on"):
            self.on = body["on"]
            return 200, {"on": True, "workspace_on": self.on}
        if (method, path) == ("PUT", "/v1/mac/seal-key"):
            self.ws_seal = body["envelope"]
            return 201, {}
        if (method, path) == ("GET", "/v1/mac/devices"):
            return 200, {
                "on": True,
                "workspace_on": self.on,
                "items": [self.mac.device_row(self.ticked)] if self.mac else [],
            }
        if (method, path) == ("POST", "/v1/mac/blobs"):
            bid = f"b_{len(self.blobs)}"
            self.blobs[bid] = bytes(body)
            return 201, {"blob_id": bid, "size": len(body), "sha256": hashlib.sha256(body).hexdigest()}
        if (method, path) == ("POST", "/v1/mac/requests"):
            env = body["envelope"]
            outer = msgsig.read_strict_json(msgsig.b64url_decode_strict(env["signed"]))
            self.posts.append(outer["id"])
            if outer["id"] in self.requests:
                if self.requests[outer["id"]]["env"] != env:
                    e = mac.Refused("replayed")
                    e.status = 409
                    raise e
                return 200, {"id": outer["id"], "status": "duplicate"}
            self.requests[outer["id"]] = {"env": env, "outer": outer}
            return 201, {"id": outer["id"], "status": "queued"}
        if method == "GET" and path.startswith("/v1/mac/results"):
            return 200, {"items": list(self.results)}
        if (method, path) == ("POST", "/v1/mac/results/ack"):
            self.results = [r for r in self.results if r["id"] not in body["ids"]]
            return 200, {"acked": len(body["ids"])}
        raise AssertionError(f"unexpected {method} {path}")

    def fetch(self, root, bid):
        return self.blobs[bid]

    # ---- the Mac's side of the relay
    def mac_answers(self, ws_pub: bytes, **kw):
        """The Mac takes every waiting request and answers it (or answers nothing for kinds it skips)."""
        for rid, r in list(self.requests.items()):
            if r.get("taken"):
                continue
            r["taken"] = True
            blob = self.blobs.get(r["outer"]["sealed"].get("blob_id"))
            outer, obj, file = self.mac.open_request(r["env"], blob, ws_pub=ws_pub)
            if outer["action"] in ("mac.check", "mac.cancel"):
                r["obj"] = obj
                continue
            status, res, f, reason = self.mac.run(outer, obj, file)
            m, sealed_blob = self.mac.result(outer, status, res, f, reason)
            if sealed_blob:
                bid = f"b_{len(self.blobs)}"
                self.blobs[bid] = sealed_blob
                m["sealed"]["blob_id"] = bid
            env = self.mac.sign_result(m)
            self.results.append(
                {
                    "id": m["id"],
                    "kind": "res",
                    "from": self.mac.id,
                    "to": outer["from"],
                    "envelope": env,
                    "reply_to": outer["id"],
                    "status": status,
                }
            )
            r["seen_obj"] = obj


@pytest.fixture
def ed():
    return Ed25519PrivateKey.generate()


@pytest.fixture
def rig(ws, monkeypatch, ed):
    relay = FakeRelay()
    relay.mac = TestMac()
    pub = ed.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    monkeypatch.setattr(mac, "_call", relay.call)
    monkeypatch.setattr(mac, "_fetch_blob", relay.fetch)
    monkeypatch.setattr(mac, "_ws_id", lambda root: WS)
    monkeypatch.setattr(mac, "_ws_name", lambda root: "Pilatus")
    monkeypatch.setattr(mac, "_ws_sign_key", lambda root: pub)

    def sign_v1(root, purpose, data):
        return {
            "sig_v": 1,
            "key_id": msgsig.key_id(pub),
            "signed": msgsig.b64url(data),
            "sig": msgsig.b64url(ed.sign(mc.sig_input(purpose, data))),
        }

    monkeypatch.setattr(mac, "_sign_v1", sign_v1)
    from orch import net

    monkeypatch.setattr(net, "secrets_dir", lambda root: root / ".orch" / "secrets")
    attached = {}

    def attach(root, tid, name, data, by, **kw):
        p = root / ".orch" / "tickets" / tid / "artifacts" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        attached[name] = data
        return {"name": name}

    from orch import tickets

    monkeypatch.setattr(tickets, "attach", attach)
    api.add_part(ws, api.Who(helper=False, by="human:anna", ticket=None), "mac")
    return relay, pub, attached


def _check(ws, relay, pub):
    """The whole key check: commit, our nonce, reveal, code A on the Mac, code B here."""
    m = relay.mac
    env = m.commit(WS, pub)
    rid = json.loads(msgsig.b64url_decode_strict(env["signed"]))["round"]
    relay.results.append({"id": "mk_1", "kind": "check", "from": m.id, "to": WS, "envelope": env})
    mac.collect(ws)
    req = next(r for r in relay.requests.values() if r["outer"]["action"] == "mac.check")
    req["taken"] = True
    _o, obj, _f = m.open_request(req["env"], ws_pub=pub)
    assert obj["args"]["round"] == rid
    nw = msgsig.b64url_decode_strict(obj["args"]["nw"])
    relay.results.append({"id": "mk_2", "kind": "check", "from": m.id, "to": WS, "envelope": m.reveal(rid)})
    mac.collect(ws)
    a, b = m.codes(rid, nw)
    st = mac.status(ws)
    assert st["code"]["code_a"] == a  # the person types this on the Mac
    m.accept_ws(rid)
    m.take_ws_seal(WS, relay.ws_seal)
    return b


def ws_statement(env, pub):
    from mac_testmac import verify_ws

    return verify_ws(env, "seal-key", pub)


def helper(monkeypatch, ticket="t_abc123"):
    monkeypatch.setenv("ORCH_RUN", "r_run0001")
    monkeypatch.setenv("ORCH_AGENT", "claude")
    monkeypatch.setenv("ORCH_TICKET", ticket)
    return api.who_from_env()


def test_turning_this_mac_on_tells_the_relay_and_publishes_a_signed_seal_key(ws, rig):
    relay, pub, _ = rig
    assert relay.on is True
    st = ws_statement(relay.ws_seal, pub)
    assert st["ws"] == WS and st["name"] == "Pilatus" and len(msgsig.b64url_decode_strict(st["seal"])) == 65
    assert store.settings(ws)["parts"]["mac"]["on"] is True


def test_nothing_goes_to_an_unchecked_mac(ws, rig, monkeypatch):
    who = helper(monkeypatch)
    with pytest.raises(mac.Refused, match="not checked"):
        mac.send(ws, who, "mac.screenshot", {"target": "window"})


def test_key_check_with_a_wrong_code_b_changes_nothing(ws, rig):
    relay, pub, _ = rig
    b = _check(ws, relay, pub)
    wrong = f"{(int(b) + 1) % 10**6:06d}"
    with pytest.raises(mac.Refused, match="does not match"):
        mac.check_code_b(ws, wrong)
    assert mac.load(ws)["macs"][relay.mac.id]["checked"] is False
    with pytest.raises(mac.Refused, match="No key check waits"):
        mac.check_code_b(ws, b)  # the round is spent


def test_a_helper_gets_a_screenshot_and_a_file_on_its_ticket(ws, rig, monkeypatch):
    relay, pub, attached = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    who = helper(monkeypatch)
    r = mac.send(ws, who, "mac.screenshot", {"target": "window"})
    relay.mac_answers(pub)
    rec = mac.wait_for(ws, r["id"], 5)
    assert rec["state"] == "done"
    shot = rec["result"]["file"]
    assert shot.startswith("mac-screenshot-") and attached[shot] == PNG
    r = mac.send(ws, who, "mac.files_get", {"folder": "f_clients", "path": "offer.pdf"})
    relay.mac_answers(pub)
    rec = mac.wait_for(ws, r["id"], 5)
    assert attached[rec["result"]["file"]] == b"%PDF-1.7 offer"
    # both stay on the workspace: the relay's blob check refuses them
    from orch import macheld

    for data in (PNG, b"%PDF-1.7 offer"):
        with pytest.raises(Exception, match="came from your Mac"):
            macheld.refuse_if_held(ws, data)


def test_ticket_and_run_come_from_the_helpers_run_never_from_its_arguments(ws, rig, monkeypatch, capsys):
    relay, pub, _ = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    helper(monkeypatch)
    rc = cli.main(["--dir", str(ws), "mac", "there", "--ticket", "t_other1", "--wait", "0", "--json"])
    assert rc != 0 and "own ticket" in capsys.readouterr().out
    rc = cli.main(["--dir", str(ws), "mac", "there", "--wait", "0", "--json"])
    assert rc == 0
    relay.mac_answers(pub)
    req = list(relay.requests.values())[-1]
    assert req["seen_obj"]["ticket"] == {"id": "t_abc123", "title": "Offerte Helvetia v2"}
    assert req["seen_obj"]["run"] == "r_run0001"


def test_the_second_lock_and_https_only(ws, rig, monkeypatch, capsys):
    relay, pub, _ = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    mac.set_feature(ws, "clipboard", False)
    who = helper(monkeypatch)
    with pytest.raises(mac.Refused, match="turned off"):
        mac.send(ws, who, "mac.clipboard_set", {"text": "x"})
    rc = cli.main(["--dir", str(ws), "mac", "open", "http://example.com", "--json"])
    assert rc != 0 and "https" in capsys.readouterr().out


def test_a_result_signed_by_another_key_or_for_no_request_is_ignored(ws, rig, monkeypatch):
    relay, pub, attached = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    who = helper(monkeypatch)
    r = mac.send(ws, who, "mac.screenshot", {})
    real = relay.mac
    relay.mac = TestMac(real.id)  # same id, other keys: a relay that swapped them
    relay.mac.seen = set()
    relay.mac.ws_seal = real.ws_seal
    relay.mac.seal = real.seal
    relay.mac_answers(pub)
    relay.mac = real
    out = mac.collect(ws)
    assert out["ignored"] == 1 and not attached
    assert mac.request(ws, r["id"])["state"] == "open"


def test_not_delivered_is_a_hint_and_a_late_signed_answer_counts(ws, rig, monkeypatch):
    relay, pub, _attached = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    who = helper(monkeypatch)
    r = mac.send(ws, who, "mac.open_url", {"url": "https://example.com"})
    relay.results.append(
        {
            "id": "mr_1",
            "kind": "relay",
            "relay": True,
            "status": "not_delivered",
            "reply_to": r["id"],
            "envelope": None,
        }
    )
    mac.collect(ws)
    rec = mac.request(ws, r["id"])
    assert rec["state"] == "not_delivered"
    assert "not known whether it ran" in mac.explain(rec) and "Do not send it again" in mac.explain(rec)
    relay.mac_answers(pub)
    mac.collect(ws)
    assert mac.request(ws, r["id"])["state"] == "done"


def test_a_retry_resends_the_same_bytes(ws, rig, monkeypatch):
    relay, pub, _ = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    who = helper(monkeypatch)
    relay.offline = True
    with pytest.raises(mac.Refused):
        mac.send(ws, who, "mac.status", {})  # the devices call fails first: nothing stored
    relay.offline = False
    mac.ensure_seal_key(ws)
    st = mac.load(ws)
    # the post fails after the request is stored
    real = relay.call

    def flaky(root, method, path, body=None, timeout=60):
        if path == "/v1/mac/requests" and not getattr(flaky, "done", False):
            flaky.done = True
            e = mac.Refused("no answer")
            e.status = None
            raise e
        return real(root, method, path, body, timeout)

    monkeypatch.setattr(mac, "_call", flaky)
    r = mac.send(ws, who, "mac.status", {})
    st = mac.load(ws)
    assert st["requests"][r["id"]]["posted"] is False
    mac.collect(ws)
    assert relay.requests[r["id"]]["env"] == st["requests"][r["id"]]["envelope"]
    assert mac.load(ws)["requests"][r["id"]]["posted"] is True


def test_requests_are_limited_here_too(ws, rig, monkeypatch):
    relay, pub, _ = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    who = helper(monkeypatch)
    for _ in range(mac.PER_MINUTE):
        mac.send(ws, who, "mac.status", {})
    with pytest.raises(mac.Refused, match="Too many requests"):
        mac.send(ws, who, "mac.status", {})


def test_a_big_file_goes_sealed_as_a_blob_and_the_seal_key_changes_daily(ws, rig, monkeypatch):
    relay, pub, attached = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    who = helper(monkeypatch)
    big = b"%PDF-1.7 " + b"x" * (70 * 1024)
    relay.mac.folders["f_clients"]["files"]["big.pdf"] = big
    r = mac.send(ws, who, "mac.files_get", {"folder": "f_clients", "path": "big.pdf"})
    relay.mac_answers(pub)
    rec = mac.wait_for(ws, r["id"], 5)
    assert attached[rec["result"]["file"]] == big
    first = mac.ensure_seal_key(ws)
    later = mac.ensure_seal_key(ws, now_ms=first["created_ms"] + mac.DAY_MS + 1)
    assert later["created_ms"] != first["created_ms"]
    st = ws_statement(relay.ws_seal, pub)
    assert st["created_ms"] == later["created_ms"]


def test_files_put_sends_a_ticket_file_sealed(ws, rig, monkeypatch):
    relay, pub, _attached = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    helper(monkeypatch)
    art = ws / ".orch" / "tickets" / "t_abc123" / "artifacts"
    art.mkdir(parents=True)
    (art / "report.pdf").write_bytes(b"%PDF-1.7 report")
    rc = cli.main(["--dir", str(ws), "mac", "files", "put", "report.pdf", "--wait", "0", "--json"])
    assert rc == 0
    relay.mac_answers(pub)
    req = list(relay.requests.values())[-1]
    assert req["seen_obj"]["args"] == {"name": "report.pdf"}


def test_this_mac_needs_the_person_to_turn_it_on(ws, monkeypatch):
    who = helper(monkeypatch)
    with pytest.raises(mac.Refused, match="This Mac is not turned on"):
        mac.send(ws, who, "mac.status", {})
    with pytest.raises(mac.Refused, match="Only the person"):
        api.add_part(ws, who, "mac")


def test_a_failed_ack_brings_the_answer_again_but_the_file_lands_once(ws, rig, monkeypatch):
    relay, pub, attached = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    who = helper(monkeypatch)
    r = mac.send(ws, who, "mac.screenshot", {})
    relay.mac_answers(pub)
    real = relay.call

    def no_ack(root, method, path, body=None, timeout=60):
        if path == "/v1/mac/results/ack":
            raise mac.Refused("The relay can't be reached right now.")
        return real(root, method, path, body, timeout)

    monkeypatch.setattr(mac, "_call", no_ack)
    assert mac.collect(ws)["settled"] == [r["id"]]
    assert mac.request(ws, r["id"])["state"] == "done"  # saved although the ack failed
    monkeypatch.setattr(mac, "_call", real)
    again = mac.collect(ws)  # the relay brings it again: ignored, acked
    assert again["settled"] == [] and len(attached) == 1 and not relay.results


def test_an_answer_that_does_not_open_says_it_ran(ws, rig, monkeypatch):
    relay, pub, attached = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    who = helper(monkeypatch)
    r = mac.send(ws, who, "mac.clipboard_set", {"text": "hello"})
    relay.mac_answers(pub)

    def broken(*_a):
        raise mac.mc.Bad("does_not_open")

    monkeypatch.setattr(mac, "_open_with_seal_keys", broken)
    mac.collect(ws)
    rec = mac.request(ws, r["id"])
    assert rec["state"] == "unreadable" and not attached
    assert "It ran on the Mac" in mac.explain(rec) and "Do not send it again" in mac.explain(rec)


def test_an_old_key_check_step_starts_no_round(ws, rig, monkeypatch):
    relay, pub, _attached = rig
    env = relay.mac.commit(WS, pub)
    relay.results.append({"id": "mk_9", "kind": "check", "from": relay.mac.id, "to": WS, "envelope": env})
    later = mac._now_ms() + mac.ROUND_MS + 1000
    monkeypatch.setattr(mac, "_now_ms", lambda: later)
    mac.collect(ws)
    assert not any(x["outer"]["action"] == "mac.check" for x in relay.requests.values())
    assert mac.status(ws).get("code") is None


def test_files_put_takes_only_the_own_tickets_files_or_plain_workspace_files(ws, monkeypatch):
    from orch_personal import cli_mac

    who = helper(monkeypatch)
    other = ws / ".orch" / "tickets" / "t_other1" / "artifacts"
    other.mkdir(parents=True)
    (other / "secret-plan.md").write_text("theirs")
    own = ws / ".orch" / "tickets" / "t_abc123" / "artifacts"
    own.mkdir(parents=True, exist_ok=True)
    (own / "report.md").write_text("mine")
    (ws / "notes.md").write_text("plain")
    assert cli_mac._put_bytes(ws, who, "report.md") == ("report.md", b"mine")
    assert cli_mac._put_bytes(ws, who, "notes.md") == ("notes.md", b"plain")
    for ref in ("../../t_other1/artifacts/secret-plan.md", ".orch/tickets/t_other1/artifacts/secret-plan.md"):
        with pytest.raises(mac.Refused):
            cli_mac._put_bytes(ws, who, ref)
    with pytest.raises(mac.Refused):  # a Mac's file names ignore case
        cli_mac._put_bytes(ws, who, ".ORCH/tickets/t_other1/artifacts/secret-plan.md")


def test_the_page_shows_the_mac_code_a_and_the_switches_and_takes_code_b(ws, rig):
    """ORCH-4453: the This Mac part of the Personal page reads and writes through the page server."""
    from orch_personal import server

    relay, pub, _ = rig
    page = server._mac_page(ws)
    assert page["on"] is True and [f["id"] for f in page["features"]] == list(mac.FEATURES)
    assert all(f["on"] for f in page["features"]) and page["features"][1]["label"] == "Screenshot"
    b = _check(ws, relay, pub)
    page = server._mac_page(ws)
    assert page["code"]["code_a"] and page["macs"][0]["checked"] is False
    with pytest.raises(mac.Refused, match="six digits"):
        server._act(ws, "mac_code_b", {"code": "12ab"})
    assert server._act(ws, "mac_code_b", {"code": b})["checked"] is True
    assert server._mac_page(ws)["macs"][0]["checked"] is True
    page = server._act(ws, "mac_feature", {"feature": "clipboard", "on": False})
    assert {f["id"]: f["on"] for f in page["features"]}["clipboard"] is False
    with pytest.raises(mac.Refused):
        server._act(ws, "mac_feature", {"feature": "clipboard", "on": "no"})
    with pytest.raises(mac.Refused):
        server._act(ws, "mac_feature", {"feature": "mouse", "on": True})


def test_the_page_shows_this_mac_off_without_asking_the_relay(ws):
    from orch_personal import server

    page = server._mac_page(ws)
    assert page["on"] is False and page["macs"] == [] and len(page["features"]) == len(mac.FEATURES)


def test_a_helper_cannot_change_the_second_lock_through_the_page(ws, rig, monkeypatch):
    from orch_personal import server

    helper(monkeypatch)
    monkeypatch.setattr(server, "_person", api.who_from_env)
    with pytest.raises(mac.Refused, match="Only the person"):
        server._act(ws, "mac_feature", {"feature": "clipboard", "on": False})
    with pytest.raises(mac.Refused, match="Only the person"):
        server._act(ws, "mac_code_b", {"code": "123456"})


def test_a_checked_mac_with_another_key_needs_a_new_check_on_the_page_and_home(ws, rig):
    """ORCH-4453: the page and Home say which Mac changed, and a new check clears it."""
    from orch_personal import server

    relay, pub, _ = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    mid = relay.mac.id
    was = mac.load(ws)["macs"][mid]["fingerprint"]
    with mac.locked(ws) as st:  # the Mac shows another key than the one the person checked
        st["macs"][mid]["sign_key"] = "AAAA"
    m = server._mac_page(ws)["macs"][0]
    assert m["checked"] is False and m["changed_ms"] and m["was"] == was and m["was_checked_at"]
    home = api.today(ws, api.Who(helper=False, by="human:anna"))
    tile = next(t for t in home["parts"] if t["part"] == "mac")
    assert tile["state"] == "stopped" and tile["status"] == "1 of 1 stopped"
    assert any(
        n["part"] == "mac" and n["tone"] == "bad" and "needs a new check" in n["title"]
        for n in home["needs_you"]
    )
    import hashlib

    with mac.locked(ws) as st:  # a new round for the Mac as it is now (the Mac side is covered by _check)
        now = mac._now_ms()
        st["rounds"]["mr_again"] = {
            "state": "codes",
            "mac": mid,
            "at_ms": now,
            "codes_ms": now,
            "code_a": "111111",
            "code_b": hashlib.sha256(b"orch-mac-b222222").hexdigest(),
            "sign_key": st["macs"][mid]["sign_key"],
        }
    assert server._mac_page(ws)["code"]["until_ms"] == now + mac.ROUND_MS
    server._act(ws, "mac_code_b", {"code": "222 222"})
    m = server._mac_page(ws)["macs"][0]
    assert m["checked"] is True and not m.get("changed_ms") and not m.get("was")


def test_the_page_lists_what_helpers_asked_the_mac_and_home_shows_the_macs(ws, rig, monkeypatch):
    from orch_personal import server

    relay, pub, _ = rig
    home = api.today(ws, api.Who(helper=False, by="human:anna"))
    tile = next(t for t in home["parts"] if t["part"] == "mac")
    assert tile["state"] == "attn"  # no Mac checked yet
    mac.check_code_b(ws, _check(ws, relay, pub))
    who = helper(monkeypatch)
    r = mac.send(ws, who, "mac.screenshot", {"target": "window"})
    relay.mac_answers(pub)
    mac.wait_for(ws, r["id"], 5)
    monkeypatch.delenv("ORCH_RUN")
    page = server._mac_page(ws)
    assert page["workspace"] == "Pilatus" and page["code"] is None
    row = page["lately"][0]
    assert row["what"] == "Screenshot" and row["ended"] == "done" and row["ticket"] == "t_abc123"
    assert not any(x.get("action") for x in page["lately"])  # never the raw request
    store.update_settings(ws, lambda d: d["parts"]["mac"].setdefault("features", {}).update(files_put=False))
    home = api.today(ws, api.Who(helper=False, by="human:anna"))
    tile = next(t for t in home["parts"] if t["part"] == "mac")
    assert tile["macs"][0]["name"] and tile["uses"].endswith("off here: Put a file")


def test_odd_saved_rounds_and_requests_never_break_home_or_the_page(ws, rig):
    from orch_personal import server

    with mac.locked(ws) as st:
        st["rounds"]["mr_bad"] = {"state": "codes", "codes_ms": mac._now_ms()}  # no Mac, no code A
        st["requests"]["mq_odd"] = {"action": "mac.nothing", "at_ms": mac._now_ms()}
    home = api.today(ws, api.Who(helper=False, by="human:anna"))
    assert any(t["part"] == "mac" for t in home["parts"])
    page = server._mac_page(ws)
    assert page["code"] is None and page["lately"] == []
