"""A stand-in relay in memory with the routes of contracts/reach-link.md, between the two real sides. It checks nothing:
the relay's own checks are in relay/tests/reach.rs."""

import hashlib
import json
import threading

from orch import msgsig
from orch.errors import Refused

URL = "https://relay.test"


def refuse(status, text="no"):
    e = Refused(text)
    e.status = status
    return e


class FakeRelay:
    def __init__(self, ws, sign_key):
        self.ws, self.sign_key = ws, msgsig.b64url(sign_key)
        self.codes, self.computers, self.to_ws, self.to_computer = {}, {}, [], []
        self.blobs, self.ws_seal, self.offline, self.posts = {}, None, False, []
        self.lock = threading.RLock()

    def key_of(self, root):
        """The key the workspace folder has now: the click-through starts this relay before orch made one."""
        from orch import signkey

        key = signkey.public_key(root)
        self.sign_key = msgsig.b64url(key) if key else ""

    def _signed(self, env):
        return msgsig.read_strict_json(msgsig.b64url_decode_strict(env["signed"]))

    def handle(self, method, path, body, device=None):
        path = path.partition("?")[0]
        with self.lock:
            if self.offline:
                raise refuse(None, "The relay can't be reached right now.")
            if path.startswith("/v1/reach/computer/"):
                return self._computer(method, path.removeprefix("/v1/reach/computer/"), body, device)
            return self._workspace(method, path.removeprefix("/v1/reach/"), body)

    def _workspace(self, method, what, body):
        if what == "codes":
            code, pid = f"rj_{len(self.codes)}", f"ph_{len(self.codes):010d}"
            self.codes[code] = pid
            return {"code": code, "computer": pid, "expires": "2027-01-01T00:00:00Z"}
        if what == "seal-key":
            self.ws_seal = body["envelope"]
        elif what == "computers":
            return {"items": list(self.computers.values())}
        elif what.startswith("computers/"):
            if self.computers.pop(what.partition("/")[2], None) is None:
                raise refuse(404)
        elif what == "requests":
            m = self._signed(body["envelope"])
            self.posts.append(body["envelope"])
            if m["to"] not in self.computers:
                raise refuse(403, "This is not a reach computer of this workspace.")
            if not any(x["id"] == m["id"] for x in self.to_computer):
                self.to_computer.append({"id": m["id"], "envelope": body["envelope"], "to": m["to"]})
        elif what == "results":
            return {"items": list(self.to_ws)}
        elif what == "results/ack":
            self.to_ws = [x for x in self.to_ws if x["id"] not in body["ids"]]
        else:
            raise AssertionError(what)
        return {}

    def _computer(self, method, what, body, device):
        if what == "join":
            pid = self.codes.pop(body["code"], None)
            if pid is None:
                raise refuse(410, "This code was used or ran out. Ask the workspace for a new one.")
            self.computers[pid] = {
                "id": pid, "name": body["name"], "sign_key": body["sign_key"], "seal": None, "online": True,
                "last_seen": "2027-01-01T00:00:00Z",
            }  # fmt: skip
            return {"computer": pid, "token": "rc_x", "workspace": self._place()}
        if device not in self.computers:
            raise refuse(401)
        if what == "seal-key":
            self.computers[device]["seal"] = body["envelope"]
        elif what == "switch":
            self.computers[device]["switch"] = {"on": body["on"], "since": "2027-01-02T00:00:00Z"}
        elif what == "place":
            return self._place()
        elif what == "requests":
            return {"items": [x for x in self.to_computer if x["to"] == device]}
        elif what == "ack":
            self.to_computer = [x for x in self.to_computer if x["id"] != body["id"]]
        elif what == "results":
            self.to_ws.append({"id": self._signed(body["envelope"])["id"], "envelope": body["envelope"]})
        elif what == "blobs":
            self.blobs[bid := f"b_{len(self.blobs):016d}"] = body
            return {"blob_id": bid, "size": len(body), "sha256": hashlib.sha256(body).hexdigest()}
        elif what == "leave":
            self.computers.pop(device)
        else:
            raise AssertionError(what)
        return {}

    def _place(self):
        return {
            "id": self.ws,
            "name": "Sales",
            "sign_key": {"public_key": self.sign_key},
            "seal": self.ws_seal,
        }

    # ---- in place of the two ways out

    def for_workspace(self, root, method, path, body=None, timeout=45):
        return self.handle(method, path, body)

    def net_call(self, method, url, headers=None, body=None, timeout=120, limit=None):
        """The computer's calls, and a file for the workspace."""
        path = url.removeprefix(URL)
        if "/blobs/" in path:
            return 200, self.blobs[path.rpartition("/")[2]]
        assert "X-Orch-Mac-Sig" in headers
        body = body if path.endswith("/blobs") else json.loads(body or b"null")
        return 200, json.dumps(self.handle(method, path, body, headers["X-Orch-Computer"])).encode()
