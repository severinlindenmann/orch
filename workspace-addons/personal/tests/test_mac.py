"""This Mac, the workspace side (ORCH-4452): key check, sealed and signed requests, signed answers onto the
ticket, the rules of this side. The relay is a small fake in memory with the routes of relay-api.md "A person's
Mac"; the Mac is tests/mac_testmac.py."""

import hashlib
import json
import os
import subprocess
import sys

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

    def call(self, root, method, path, body=None, timeout=60, limit=None):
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
            bid = f"b_{len(self.blobs):016d}"  # the form the relay makes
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

    def fetch(self, root, bid, size):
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
                bid = f"b_{len(self.blobs):016d}"  # the form the relay makes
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


def claim(ticket="t_abc123", run="r_run0001", **kw):
    """The claim orch keeps of a run; by default held by this process, the parent of every command here."""
    from pathlib import Path

    from orch import procs, runs

    me = {"pid": os.getpid(), "pid_started": procs.pid_started(os.getpid())}
    rec = {"schema": "orch.run/1", "ticket": ticket, "run": run, "host": runs.host(), **me, **kw}
    runs._write(Path(os.environ["ORCH_ROOT"]), rec)


def helper(monkeypatch, ticket="t_abc123"):
    claim(ticket)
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


def _other_ticket(ws):
    (ws / ".orch" / "tickets" / "t_other1.json").write_text(
        json.dumps({"id": "t_other1", "key": "DM1-13", "title": "Löhne 2027", "status": "active"}),
        encoding="utf-8",
    )


def test_a_helper_cannot_name_another_ticket_or_run_through_the_variables(ws, rig, monkeypatch):
    """ORCH-5174 C1: a helper sets ORCH_TICKET and ORCH_RUN in its own shell; the Mac's rules rest on both."""
    relay, pub, _ = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    helper(monkeypatch)
    _other_ticket(ws)
    before = len(relay.requests)
    monkeypatch.setenv("ORCH_RUN", "r_fresh01")  # a run id of its own making: "a run that read asks again"
    with pytest.raises(mac.Refused, match="not the ticket this helper works on"):
        mac.send(ws, api.who_from_env(), "mac.status", {})
    monkeypatch.setenv("ORCH_TICKET", "t_other1")  # a ticket nobody works on
    with pytest.raises(mac.Refused, match="not the ticket this helper works on"):
        mac.send(ws, api.who_from_env(), "mac.status", {})
    # another helper's live run, both variables right: this command does not run inside it
    from orch import procs

    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        claim("t_other1", "r_other01", pid=other.pid, pid_started=procs.pid_started(other.pid))
        monkeypatch.setenv("ORCH_RUN", "r_other01")
        with pytest.raises(mac.Refused, match="not the ticket this helper works on"):
            mac.send(ws, api.who_from_env(), "mac.status", {})
        with pytest.raises(mac.Refused, match="not the ticket this helper works on"):
            mac.session_of(ws, api.who_from_env())
    finally:
        other.kill()
        other.wait()
    assert len(relay.requests) == before  # nothing left this workspace


def test_a_helper_that_clears_its_variables_is_still_in_its_run(ws, rig, monkeypatch):
    """Without the variables it looks like the person; its process parents still say which run it is."""
    relay, pub, _ = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    claim()
    _other_ticket(ws)
    who = api.Who(helper=False, by="human:anna")
    monkeypatch.setenv("ORCH_TICKET", "t_other1")  # as `--ticket` does for the person
    with pytest.raises(mac.Refused, match="not the ticket this helper works on"):
        mac.send(ws, who, "mac.status", {})
    # the person at a terminal, inside no run: any ticket, and no run id from a variable
    claim(pid=None, pid_started=None)
    monkeypatch.setenv("ORCH_RUN", "r_fresh01")
    r = mac.send(ws, who, "mac.status", {})
    relay.mac_answers(pub)
    assert relay.requests[r["id"]]["seen_obj"]["ticket"]["id"] == "t_other1"
    assert relay.requests[r["id"]]["seen_obj"]["run"] == ""


def test_a_session_that_claimed_its_ticket_by_hand_asks_with_the_claims_run(ws, rig, monkeypatch):
    from orch import procs

    relay, pub, _ = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    me = {"claimant_pid": os.getpid(), "claimant_started": procs.pid_started(os.getpid())}
    claim(run="r_hand001", pid=None, pid_started=None, hand=True, **me)
    monkeypatch.setenv("ORCH_AGENT", "claude")  # such a session has no ORCH_RUN
    monkeypatch.setenv("ORCH_TICKET", "t_abc123")
    r = mac.send(ws, api.who_from_env(), "mac.status", {})
    relay.mac_answers(pub)
    assert relay.requests[r["id"]]["seen_obj"]["run"] == "r_hand001"


def test_where_parents_cannot_be_read_the_named_run_must_still_be_the_live_one(ws, rig, monkeypatch):
    from orch import record_hook

    relay, pub, _ = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    who = helper(monkeypatch)
    monkeypatch.setattr(record_hook, "_parents", lambda: None)  # Windows
    assert mac.send(ws, who, "mac.status", {})["id"]
    monkeypatch.setenv("ORCH_RUN", "r_fresh01")
    with pytest.raises(mac.Refused, match="not the ticket this helper works on"):
        mac.send(ws, who, "mac.status", {})


@pytest.mark.parametrize(
    "bad", ["../../admin/api/people", "b_../x", "b_0123456789ABCDEF", "b_0123456789abcde", "", None, 7]
)
def test_a_blob_id_of_another_form_never_goes_into_the_relays_address(ws, monkeypatch, bad):
    """ORCH-5174 C8."""
    from orch import net

    asked = []
    monkeypatch.setattr(net, "call", lambda method, url, *a, **k: (asked.append(url), (200, b"x"))[1])
    monkeypatch.setattr(net, "auth_headers", lambda cfg: {})
    monkeypatch.setattr(
        mac, "_relay", lambda: type("R", (), {"_cfg": staticmethod(lambda r: {"url": "https://r"})})
    )
    with pytest.raises(mc.Bad):
        mac._fetch_blob(ws, bad, 1)
    assert asked == []
    mac._fetch_blob(ws, "b_0123456789abcdef", 1)
    assert asked == ["https://r/v1/mac/blobs/b_0123456789abcdef"]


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

    def flaky(root, method, path, body=None, timeout=60, limit=None):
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

    def no_ack(root, method, path, body=None, timeout=60, limit=None):
        if path == "/v1/mac/results/ack":
            raise mac.Refused("The relay can't be reached right now.")
        return real(root, method, path, body, timeout)

    monkeypatch.setattr(mac, "_call", no_ack)
    assert mac.collect(ws)["settled"] == [r["id"]]
    assert mac.request(ws, r["id"])["state"] == "done"  # saved although the ack failed
    monkeypatch.setattr(mac, "_call", real)
    again = mac.collect(ws)  # the relay brings it again: ignored, acked
    assert again["settled"] == [] and len(attached) == 1 and not relay.results


def _two_answers(ws, relay, pub, monkeypatch):
    mac.check_code_b(ws, _check(ws, relay, pub))
    who = helper(monkeypatch)
    relay.mac.folders["f_clients"]["files"]["big.pdf"] = b"%PDF-1.7 " + b"x" * (70 * 1024)
    first = mac.send(ws, who, "mac.screenshot", {})["id"]
    second = mac.send(ws, who, "mac.files_get", {"folder": "f_clients", "path": "big.pdf"})["id"]
    relay.mac_answers(pub)
    return first, second


def _http(monkeypatch, answer):
    """The real `_fetch_blob` over a relay whose file route answers `answer()` (bytes, or a core refusal)."""
    from orch import net

    monkeypatch.setattr(mac._relay(), "_cfg", lambda root: {"url": "https://relay.invalid"})
    monkeypatch.setattr(net, "auth_headers", lambda cfg: {})
    monkeypatch.setattr(net, "call", lambda *a, **kw: (200, answer()))


def _core_refused(status):
    from orch.errors import Refused as CoreRefused

    e = CoreRefused("The relay can't be reached right now.")
    e.status = status
    return e


REAL_FETCH = mac._fetch_blob


def test_a_failed_file_download_keeps_the_other_answers_and_is_tried_again(ws, rig, monkeypatch):
    relay, pub, attached = rig
    first, second = _two_answers(ws, relay, pub, monkeypatch)
    monkeypatch.setattr(mac, "_fetch_blob", REAL_FETCH)
    up = {"now": False}

    def answer():
        if not up["now"]:
            raise _core_refused(None)
        return next(b for b in relay.blobs.values())

    _http(monkeypatch, answer)
    for _ in range(2):
        got = mac.collect(ws)
        assert got["later"] == 1 and len(attached) == 1  # the first file is on its ticket once
    assert mac.request(ws, first)["state"] == "done"
    assert mac.request(ws, second)["state"] == "open"
    assert [r["reply_to"] for r in relay.results] == [second]  # only the open one waits at the relay
    up["now"] = True
    assert mac.collect(ws)["settled"] == [second]
    assert len(attached) == 2 and not relay.results


def test_a_file_the_relay_no_longer_has_does_not_block_later_answers(ws, rig, monkeypatch):
    relay, pub, attached = rig
    first, second = _two_answers(ws, relay, pub, monkeypatch)
    relay.results.reverse()
    monkeypatch.setattr(mac, "_fetch_blob", REAL_FETCH)

    def gone():
        raise _core_refused(404)

    _http(monkeypatch, gone)
    assert mac.collect(ws) == {"settled": [second, first], "ignored": 0, "later": 0}
    assert mac.request(ws, second)["state"] == "unreadable" and len(attached) == 1 and not relay.results


def test_waiting_for_an_answer_does_not_hammer_a_relay_that_keeps_the_file_back(ws, rig, monkeypatch):
    monkeypatch.setattr(mac, "request", lambda root, rid: {"state": "open"})
    calls, clock = [], {"t": 0.0}
    monkeypatch.setattr(mac, "collect", lambda root, wait=0: calls.append(wait) or {"later": 1})
    monkeypatch.setattr(mac.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(mac.time, "sleep", lambda s: clock.update(t=clock["t"] + s))
    mac.wait_for(ws, "mq_x", 20)
    assert len(calls) == 4


def test_a_request_file_the_relay_did_not_take_is_removed(ws, rig, monkeypatch):
    relay, pub, _ = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    who = helper(monkeypatch)
    out = mac._dir(ws) / "out"
    big = b"%PDF-1.7 " + b"x" * (70 * 1024)
    kept = mac.send(ws, who, "mac.files_put", {"name": "a.pdf"}, file=big)["id"]
    real = relay.call
    for broken in ("/v1/mac/blobs", "/v1/mac/requests"):

        def refuse(root, method, path, body=None, timeout=60, limit=None, broken=broken):
            if path == broken:
                e = mac.Refused("no")
                e.status = 403
                raise e
            return real(root, method, path, body, timeout)

        monkeypatch.setattr(mac, "_call", refuse)
        with pytest.raises(mac.Refused):
            mac.send(ws, who, "mac.files_put", {"name": "b.pdf"}, file=big)
        assert [p.stem for p in out.glob("*.oms")] == [kept]
    monkeypatch.setattr(mac, "_call", real)
    (out / "mq_LEFTOVER.oms").write_bytes(b"x")  # from an older version
    mac.collect(ws)
    assert [p.stem for p in out.glob("*.oms")] == [kept]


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


def _step(ws, relay, env, n):
    relay.results.append({"id": f"mk_{n}", "kind": "check", "from": relay.mac.id, "to": WS, "envelope": env})
    mac.collect(ws)


def _start(ws, relay, pub, n):
    """A commit from the Mac; its round id and our nonce (None when the workspace gave none)."""
    env = relay.mac.commit(WS, pub)
    rid = json.loads(msgsig.b64url_decode_strict(env["signed"]))["round"]
    _step(ws, relay, env, n)
    for r in relay.requests.values():
        if r["outer"]["action"] == "mac.check" and not r.get("taken"):
            r["taken"] = True
            args = relay.mac.open_request(r["env"], ws_pub=pub)[1]["args"]
            assert args["round"] == rid
            return rid, msgsig.b64url_decode_strict(args["nw"])
    return rid, None


def test_a_new_key_check_ends_the_one_before(ws, rig):
    """Security review ORCH-4690: a relay cannot keep several rounds and show the one whose code fits."""
    relay, pub, _ = rig
    first, _nw = _start(ws, relay, pub, 1)
    second, nw = _start(ws, relay, pub, 2)
    _step(ws, relay, relay.mac.reveal(first), 3)
    assert mac.status(ws)["code"] is None  # the first round is over
    _step(ws, relay, relay.mac.reveal(second), 4)
    assert mac.status(ws)["code"]["code_a"] == relay.mac.codes(second, nw)[0]
    _start(ws, relay, pub, 5)  # also when its code was already shown
    assert mac.status(ws)["code"] is None


def test_another_mac_the_relay_names_shares_the_one_open_round(ws, rig):
    relay, pub, _ = rig
    first, _nw = _start(ws, relay, pub, 1)
    own = relay.mac
    relay.mac = TestMac("ph_othermac01")
    _start(ws, relay, pub, 2)
    relay.mac = own
    _step(ws, relay, own.reveal(first), 3)
    assert mac.status(ws)["code"] is None
    assert len(mac.load(ws)["check_starts"]) == 2


def test_a_key_check_ends_10_minutes_after_its_first_step(ws, rig, monkeypatch):
    relay, pub, _ = rig
    real, shift = mac._now_ms, [0]
    monkeypatch.setattr(mac, "_now_ms", lambda: real() + shift[0])
    rid, _nw = _start(ws, relay, pub, 1)
    with mac.locked(ws) as st:  # the reveal is new, the round is old
        st["rounds"][rid]["at_ms"] -= mac.ROUND_MS
    _step(ws, relay, relay.mac.reveal(rid), 2)
    assert mac.status(ws)["code"] is None
    rid, nw = _start(ws, relay, pub, 3)
    _step(ws, relay, relay.mac.reveal(rid), 4)
    assert mac.status(ws)["code"]
    shift[0] = mac.ROUND_MS + 1000
    with pytest.raises(mac.Refused, match="No key check waits"):
        mac.check_code_b(ws, relay.mac.codes(rid, nw)[1])


def test_only_a_few_key_checks_start_in_an_hour(ws, rig, monkeypatch):
    relay, pub, _ = rig
    real, shift = mac._now_ms, [0]
    monkeypatch.setattr(mac, "_now_ms", lambda: real() + shift[0])
    for n in range(mac.CHECKS_PER_HOUR):
        rid, nw = _start(ws, relay, pub, n)
        assert nw
    assert _start(ws, relay, pub, 20)[1] is None  # over the limit: no nonce
    _step(ws, relay, relay.mac.reveal(rid), 21)  # and the open round still works
    assert mac.status(ws)["code"]["code_a"] == relay.mac.codes(rid, nw)[0]
    with mac.locked(ws) as st:
        st["rounds"][rid]["state"] = "failed"
    assert mac.status(ws)["check_wait_s"] > 0
    with pytest.raises(mac.Refused, match="Too many key checks"):
        mac.check_code_b(ws, "123456")
    shift[0] = mac.HOUR_MS + 1000
    assert mac.status(ws)["check_wait_s"] is None
    shift[0] = 0
    with mac.locked(ws) as st:  # the same an hour later, for a commit made then
        st["check_starts"] = [t - mac.HOUR_MS for t in st["check_starts"]]
    assert _start(ws, relay, pub, 22)[1]
    assert len(mac.load(ws)["check_starts"]) == 1


def test_a_failed_send_still_counts_and_an_older_state_file_works(ws, rig, monkeypatch):
    relay, pub, _ = rig
    p = mac._state_path(ws)
    st = json.loads(p.read_text(encoding="utf-8")) if p.exists() else mac._empty()
    st.pop("check_starts", None)  # written before the limit existed
    p.write_text(json.dumps(st), encoding="utf-8")

    def lost(*a, **k):
        raise mac.Refused("The relay can't be reached right now.")

    monkeypatch.setattr(mac, "_post", lost)
    for n in range(mac.CHECKS_PER_HOUR + 3):  # the relay may have the nonce although it says no
        _step(ws, relay, relay.mac.commit(WS, pub), n)
    st = mac.load(ws)
    assert len(st["check_starts"]) == len(st["rounds"]) == mac.CHECKS_PER_HOUR


def test_a_long_answer_list_is_cut_and_read_with_a_limit(ws, rig, monkeypatch):
    relay, _pub, _ = rig
    seen = {}

    def call(root, method, path, body=None, timeout=60, limit=None):
        if path.startswith("/v1/mac/results?"):
            seen["limit"] = limit
            return 200, {"items": ["odd"] + [{"id": f"mr_{i}", "kind": "relay"} for i in range(200)]}
        if path == "/v1/mac/results/ack":
            seen["acked"] = len(body["ids"])
        return relay.call(root, method, path, body, timeout)

    monkeypatch.setattr(mac, "_call", call)
    mac.collect(ws)
    assert seen == {"limit": mac.RESULTS_BYTES, "acked": mac.RESULTS_MAX - 1}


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
    assert [f["id"] for f in page["features"] if not f["on"]] == ["control"]  # wave 2 is off until turned on
    assert page["features"][1]["label"] == "Screenshot"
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
    assert tile["macs"][0]["name"] and tile["uses"].endswith("off here: Put a file, Mouse and keyboard")


def test_odd_saved_rounds_and_requests_never_break_home_or_the_page(ws, rig):
    from orch_personal import server

    with mac.locked(ws) as st:
        st["rounds"]["mr_bad"] = {"state": "codes", "codes_ms": mac._now_ms()}  # no Mac, no code A
        st["rounds"]["mr_none"] = {"state": "codes", "at_ms": None, "mac": "ph_x", "code_a": "111111"}
        st["requests"]["mq_odd"] = {"action": "mac.nothing", "at_ms": mac._now_ms()}
    home = api.today(ws, api.Who(helper=False, by="human:anna"))
    assert any(t["part"] == "mac" for t in home["parts"])
    page = server._mac_page(ws)
    assert page["code"] is None and page["lately"] == []


# ---------------------------------------------------------------- wave 2: a watched session (ORCH-4580)


def test_mouse_and_keyboard_are_off_here_until_the_person_turns_them_on(ws, rig, monkeypatch):
    relay, pub, _ = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    who = helper(monkeypatch)
    with pytest.raises(mac.Refused, match="turned off"):
        mac.send(ws, who, "mac.session", {"minutes": 5, "apps": ["com.apple.iWork.Numbers"]})
    mac.set_feature(ws, "control", True)
    mac.send(ws, who, "mac.session", {"minutes": 5, "apps": ["com.apple.iWork.Numbers"]})


def test_a_session_can_be_ended_after_mouse_and_keyboard_was_turned_off(ws, rig, monkeypatch):
    relay, pub, _ = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    who = helper(monkeypatch)
    mac.set_feature(ws, "control", False)  # by hand, not only the default
    with pytest.raises(mac.Refused, match="turned off"):
        mac.send(ws, who, "mac.control", {"sid": "ms_" + "A" * 26})
    r = mac.send(ws, who, "mac.session_end", {"sid": "ms_" + "A" * 26})
    assert relay.requests[r["id"]]["outer"]["action"] == "mac.session_end"


@pytest.mark.parametrize(
    ("action", "state", "reason", "said"),
    [
        ("mac.open_file", "refused", "app_not_in_list", "cannot open apps"),
        ("mac.files_get", "refused", "unknown_folder", "files folders"),
        ("mac.files_get", "refused", "blocked_path", "private or outside"),
        ("mac.open_url", "refused", "not_https", "https"),
        ("mac.tell", "failed", "no_card", "orch ask"),
        ("mac.screenshot", "failed", "no_screen_permission", "Privacy & Security"),
    ],
)
def test_why_the_mac_did_not_do_it_is_said(action, state, reason, said):
    got = mac.explain({"action": action, "state": state, "decided": "rule", "reason": reason})
    assert said in got and "The person said no" not in got and "it was allowed" not in got


def test_why_a_session_did_not_start_or_a_file_did_not_come_is_said(ws):
    rec = {"action": "mac.session", "state": "refused", "decided": "rule", "reason": "front_never_listed"}
    assert "in front" in mac.explain(rec) and "already running" not in mac.explain(rec)
    rec = {"action": "mac.screenshot", "state": "failed", "reason": "upload_failed"}
    assert (
        mac.explain(rec) == "Screenshot: it ran on the Mac, but its file did not reach the relay. Ask again."
    )


def test_adding_this_mac_names_its_own_next_step(ws, rig, capsys):
    assert cli.main(["--dir", str(ws), "add", "mac"]) == 0
    out = capsys.readouterr().out
    assert "orch personal mac status" in out and "way.toml" not in out


def test_the_page_shows_a_session_as_one_row_not_each_step(ws, rig):
    from orch_personal import server

    with mac.locked(ws) as st:
        for i, action in enumerate(
            ["mac.session", *["mac.control"] * 25, "mac.screen_read", "mac.session_end"]
        ):
            st["requests"][f"mq_{i}"] = {"action": action, "at_ms": mac._now_ms(), "state": "done"}
    assert [r["what"] for r in server.mac_lately(ws)] == ["Mouse and keyboard"]


def test_a_helper_runs_a_session_steps_and_screen_land_on_its_ticket(ws, rig, monkeypatch, capsys):
    relay, pub, attached = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    mac.set_feature(ws, "control", True)
    helper(monkeypatch)
    base = ["--dir", str(ws), "mac"]
    rc = cli.main(
        [*base, "session", "start", "--app", "com.apple.iWork.Numbers", "--minutes", "5", "--wait", "0"]
    )
    assert rc == 0
    relay.mac_answers(pub)
    mac.collect(ws)
    sessions = mac.load(ws)["sessions"]  # kept when the answer came in, also without waiting
    assert sessions["t_abc123"]["sid"].startswith("ms_")
    capsys.readouterr()
    assert cli.main([*base, "do", "click", "--el", "e1", "--wait", "0"]) == 0
    assert cli.main([*base, "do", "type", "1250", "--read", "--wait", "0"]) == 0
    relay.mac_answers(pub)
    assert relay.mac.session["steps"] == [{"click": {"el": "e1"}}, {"type": "1250"}]
    mac.collect(ws)
    assert any(n.startswith("mac-screen-") for n in attached)
    # steps do not count against the 30 a minute of other requests (the relay has their own bucket)
    assert all(t for t in mac.load(ws)["sent"]) and len(mac.load(ws)["sent"]) == 1
    # the person moves the mouse: the next step is refused, the helper is told not to start again
    relay.mac.owner_moved = True
    assert cli.main([*base, "do", "press", "return", "--wait", "0"]) == 0
    relay.mac_answers(pub)
    mac.collect(ws)
    rec = list(mac.load(ws)["requests"].values())[-1]
    assert rec["state"] == "refused" and "session ended" in mac.explain(rec)
    assert "Do not start a new one" in mac.explain(rec)


def test_session_commands_check_their_shapes(ws, rig, monkeypatch, capsys):
    relay, pub, _ = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    mac.set_feature(ws, "control", True)
    helper(monkeypatch)
    base = ["--dir", str(ws), "mac"]
    assert cli.main([*base, "do", "click", "--el", "e1", "--json"]) != 0
    assert "No session" in capsys.readouterr().out
    assert cli.main([*base, "session", "start", "--app", "x.y", "--minutes", "20", "--json"]) != 0
    assert "1 to 15" in capsys.readouterr().out
    assert cli.main([*base, "do", "scroll", "--el", "e1", "--sid", "ms_" + "A" * 26, "--json"]) != 0
    assert "Scroll by" in capsys.readouterr().out
    assert (
        cli.main(
            [*base, "do", "drag", "--from", "e1", "--to", "nowhere", "--sid", "ms_" + "A" * 26, "--json"]
        )
        != 0
    )
    assert "element id" in capsys.readouterr().out


def test_a_screen_with_a_secret_is_not_kept_anywhere(ws, rig, monkeypatch):
    relay, pub, attached = rig
    mac.check_code_b(ws, _check(ws, relay, pub))
    mac.set_feature(ws, "control", True)
    who = helper(monkeypatch)
    from orch import secretscan

    monkeypatch.setattr(secretscan, "find", lambda text, root=None, **kw: [{"kind": "token", "line": 1}])
    rec = {"action": "mac.screen_read", "ticket": "t_abc123"}
    kept = mac._keep(ws, rec, {"app": "Numbers", "items": [{"value": "x"}]}, b"")
    assert kept["json"] == {} and "not kept" in kept["note"] and not attached
    rec = {"action": "mac.control", "ticket": "t_abc123"}
    kept = mac._keep(ws, rec, {"done": 1, "screen": {"items": [{"value": "x"}]}}, b"")
    assert kept["json"] == {"done": 1} and not attached
    assert who
