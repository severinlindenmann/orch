"""A stand-in workspace that signs and seals as contracts/reach.md says, and a stand-in sandbox."""

import json
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from orch import msgsig
from orch import p256seal as mc

from orch_reach import box_linux, computer, wire

WS, PH, TID = "ws_7k3f9q2m4a", "ph_n0te5x1b2c", "t_81ckf5"
DAY = wire.DAY_MS
SHA = "ab" * 32


class Workspace:
    def __init__(self):
        self.seed = bytes(range(32))
        self.sign_key = Ed25519PrivateKey.from_private_bytes(self.seed).public_key().public_bytes_raw()
        self.seal = mc.new_seal_key()

    def about(self) -> dict:
        return {
            "id": WS,
            "name": "Sales",
            "sign_key": msgsig.b64url(self.sign_key),
            "seal": msgsig.b64url(mc.pub65(self.seal)),
            "checked": True,
        }

    def body(self, command="true", addresses=("db.intern:5432",), at=None, **more) -> dict:
        at = computer.now_ms() if at is None else at
        args = {"command": command, "addresses": list(addresses), "timeout_s": 60}
        allow = {"by": "Anna Muster", "at_ms": at - 1000, "ends_ms": at + DAY}
        allow.update(more.pop("allow", {}))
        until = more.pop("until", wire.today(at + 30 * DAY).isoformat())
        ticket = {"id": more.pop("tid", TID), "title": more.pop("title", "Check the stock export")}
        return {
            "v": 1, "ticket": ticket, "run": "r_4f8a2c", "allow": allow,
            "ok": {"until": until, "sha256": SHA}, "args": {**args, **more},
        }  # fmt: skip

    def request(self, seal_pub, body, action="reach.run", at=None, seed=None, **outer) -> dict:
        at = computer.now_ms() if at is None else at
        rid = outer.pop("id", None) or mc.new_id("rq_")
        about = wire.info("req", rid, WS, PH, action)
        m = {
            "v": 1, "id": rid, "from": WS, "to": PH, "type": "reach", "action": action, "created_ms": at,
            "expires_ms": at + 120_000, "sealed": {"inline": msgsig.b64url(wire.seal(seal_pub, about, body))},
        }  # fmt: skip
        return msgsig.sign(seed or self.seed, "msg", mc.compact({**m, **outer}))

    def end(self, seal_pub, at=None, tid=TID) -> dict:
        body = {"v": 1, "ticket": {"id": tid, "title": "x"}, "args": {}}
        return self.request(seal_pub, body, "reach.end", at)

    def read(self, sign_pub, env, action="reach.run", blobs=None) -> tuple[dict, tuple | None]:
        """The computer's answer, checked as the workspace checks it."""
        r = mc.verify_v2(env, "msg", sign_pub)
        assert wire.fits("result", r), r
        if "sealed" not in r:
            return r, None
        s = r["sealed"]
        raw = msgsig.b64url_decode_strict(s["inline"]) if "inline" in s else blobs[s["blob_id"]]
        body, data = wire.open_sealed([self.seal], wire.info("res", r["id"], PH, WS, action), raw)
        return r, (body, *wire.result_frame(body, data))


class Box:
    """Stands in for the sandbox: runs nothing, remembers what it was asked."""

    def __init__(self, **outcome):
        self.outcome, self.calls, self.hold, self.then = outcome, [], False, lambda: None

    def why_not(self, system):
        return None

    def run(self, system, command, addresses, **how):
        self.calls.append((command, addresses, how))
        how["work"].write_bytes(b"kept")
        until = time.monotonic() + 20
        while self.hold and time.monotonic() < until:
            if why := how["stop"]():
                return box_linux.Outcome(why=why)
            time.sleep(0.01)
        self.then()
        return box_linux.Outcome(**{"exit": 0, "out": b"42\n", **self.outcome})


class Blobs:
    def __init__(self, fail=False):
        self.kept, self.fail = {}, fail

    def upload(self, data):
        if self.fail:
            raise OSError("no way out")
        self.kept[bid := f"b_{len(self.kept):016d}"] = data
        return bid

    def fetch(self, blob_id, size):
        return self.kept[blob_id]


def ready(folder, engine, link=None, addresses=("db.intern:5432",), system=None, **how):
    """A computer that is connected, listed, dated and on."""
    c = computer.Computer(folder, engine=engine, link=link, shared=how.pop("shared", lambda: None), **how)
    ws, pub = Workspace(), c.make_keys()
    c.belong(PH, ws.about())
    c.set_addresses(list(addresses))
    c.set_until(wire.today(c.clock() + 60 * DAY).isoformat())
    (folder / "system").symlink_to(system) if system else (folder / "system").mkdir()
    c.turn_on()
    return c, ws, pub


def ask(c, ws, pub, env, action="reach.run", blobs=None):
    """(answer, opened) or None when it stays silent."""
    rid = c.take(env)
    return None if rid is None else ws.read(pub["key"], c.answers()[rid], action, blobs)


def log(c) -> list[str]:
    return (c.folder / "log.txt").read_text(encoding="utf-8").splitlines()


def tampered(env: dict, **new) -> dict:
    m = json.loads(msgsig.b64url_decode_strict(env["signed"]))
    return {**env, "signed": msgsig.b64url(mc.compact({**m, **new}))}
