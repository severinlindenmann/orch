"""A test Mac (ORCH-4452): what orch Companion does on the wire, in Python, for the workspace tests and the
end-to-end test against the real relay (e2e/scenarios_mac.py). It signs with P-256 (sig_v 2), opens requests
sealed to its seal key, checks the workspace's signature with the key it checked, runs a fake action and seals the
answer to the workspace's seal key. Its "Mac" is a dict of files and a fixed screenshot; nothing touches this
computer."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from orch import msgsig

from orch_personal import maccrypto as mc

# a real 1x1 PNG
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def b64(b: bytes) -> str:
    return msgsig.b64url(b)


class TestMac:
    __test__ = False  # not a pytest class

    def __init__(self, device: str = "ph_testmac001"):
        self.sign = mc.new_seal_key()  # any P-256 key; on a real Mac it lives in the Secure Enclave
        self.seal = mc.new_seal_key()
        self.id = device
        self.seen: set[str] = set()
        self.ws_keys: dict[str, bytes] = {}  # checked workspace sign keys
        self.ws_seal: dict[str, bytes] = {}
        self.folders = {
            "f_clients": {"name": "Clients", "files": {"offer.pdf": b"%PDF-1.7 offer", "notes.txt": b"hello"}}
        }
        self.clipboard = ""
        self.rule = {}  # action -> "refuse" to say no
        self.rounds: dict[str, dict] = {}

    @property
    def pub(self) -> bytes:
        return mc.pub33(self.sign)

    def seal_statement(self, created_ms: int | None = None) -> dict:
        s = {
            "v": 1,
            "device": self.id,
            "seal": b64(mc.pub65(self.seal)),
            "created_ms": created_ms or int(time.time() * 1000),
        }
        return mc.envelope_v2(self.sign, "seal-key", mc.compact(s))

    def device_row(self, ticked: bool = True) -> dict:
        return {
            "id": self.id,
            "name": "Test MacBook",
            "kind": "computer",
            "person": {"id": "rp_x", "name": "Anna"},
            "online": True,
            "last_seen": "2026-12-20T10:00:00Z",
            "ticked": ticked,
            "sign_key": {"alg": "p256", "public_key": b64(self.pub), "key_id": mc.key_id(self.pub)},
            "seal": self.seal_statement(),
        }

    # ---- the workspace's keys
    def take_ws_seal(self, ws: str, env: dict) -> None:
        """A workspace seal statement, signed by the workspace key the Mac checked."""
        m = verify_ws(env, "seal-key", self.ws_keys[ws])
        assert m["ws"] == ws
        self.ws_seal[ws] = msgsig.b64url_decode_strict(m["seal"])

    # ---- the key check (mac.md §1.2)
    def commit(self, ws: str, ws_pub: bytes) -> dict:
        rid = mc.new_id("kr_")
        nm = os.urandom(32)
        self.rounds[rid] = {"ws": ws, "ws_pub": ws_pub, "nm": nm}
        return self._check(ws, rid, "commit", mc.check_commit(rid, self.pub, ws_pub, nm))

    def reveal(self, rid: str) -> dict:
        r = self.rounds[rid]
        return self._check(r["ws"], rid, "reveal", r["nm"])

    def _check(self, ws: str, rid: str, step: str, value: bytes) -> dict:
        m = {
            "v": 1,
            "id": mc.new_id("mk_"),
            "from": self.id,
            "to": ws,
            "type": "mac_check",
            "round": rid,
            "step": step,
            "value": b64(value),
            "created_ms": int(time.time() * 1000),
        }
        return mc.envelope_v2(self.sign, "msg", mc.compact(m))

    def codes(self, rid: str, nw: bytes) -> tuple[str, str]:
        r = self.rounds[rid]
        t = mc.check_transcript(rid, r["ws_pub"], self.pub, r["nm"], nw)
        return mc.check_code("A", t), mc.check_code("B", t)

    def accept_ws(self, rid: str) -> None:
        r = self.rounds[rid]
        self.ws_keys[r["ws"]] = r["ws_pub"]

    # ---- requests
    def open_request(
        self, env: dict, blob: bytes | None = None, ws_pub: bytes | None = None
    ) -> tuple[dict, dict, bytes]:
        """(outer, sealed json, file) of a request; checks the workspace signature first."""
        signed = msgsig.b64url_decode_strict(env["signed"])
        outer = msgsig.read_strict_json(signed)
        ws = outer["from"]
        verify_ws(env, "msg", ws_pub or self.ws_keys[ws])
        assert outer["to"] == self.id and outer["type"] == "mac"
        assert (ws, outer["id"]) not in self.seen, "seen request"
        self.seen.add((ws, outer["id"]))
        sealed = (
            mc.msgsig.b64url_decode_strict(outer["sealed"]["inline"]) if "inline" in outer["sealed"] else blob
        )
        if "blob_id" in outer["sealed"]:
            assert hashlib.sha256(sealed).hexdigest() == outer["sealed"]["sha256"]
        pt = mc.open_sealed(self.seal, mc.seal_info("req", outer["id"], ws, self.id, outer["action"]), sealed)
        obj, file = mc.unframe(pt)
        return outer, obj, file

    def run(self, outer: dict, obj: dict, file: bytes) -> tuple[str, dict, bytes, str | None]:
        """(status, result json, result file, reason) for one action on the fake Mac."""
        act, a = outer["action"], obj["args"]
        if self.rule.get(act) == "refuse":
            return "refused", {}, b"", "rule"
        if act == "mac.status":
            return "done", {"present": "at_mac"}, b"", None
        if act == "mac.screenshot":
            return "done", {"name": "screenshot.png"}, PNG, None
        if act == "mac.whats_open":
            return (
                "done",
                {"front_app": "Safari", "apps": [{"name": "Safari", "windows": ["Offer"]}]},
                b"",
                None,
            )
        if act == "mac.files_list":
            if "folder" not in a:
                return (
                    "done",
                    {"items": [{"folder": k, "name": v["name"]} for k, v in self.folders.items()]},
                    b"",
                    None,
                )
            fs = self.folders[a["folder"]]["files"]
            return (
                "done",
                {
                    "items": [
                        {"name": n, "kind": "file", "size": len(b), "modified": "2026-12-01"}
                        for n, b in fs.items()
                    ]
                },
                b"",
                None,
            )
        if act == "mac.files_get":
            data = self.folders[a["folder"]]["files"][a["path"]]
            return "done", {"name": a["path"]}, data, None
        if act == "mac.files_read":
            return (
                "done",
                {"name": a["path"], "text": self.folders[a["folder"]]["files"][a["path"]].decode()},
                b"",
                None,
            )
        if act == "mac.files_put":
            return "done", {"put_id": "p_1", "path": "Downloads/From orch/" + a["name"]}, b"", None
        if act == "mac.clipboard_set":
            self.clipboard = a["text"]
            return "done", {"done": True}, b"", None
        if act == "mac.clipboard_get":
            return "done", {"text": self.clipboard}, b"", None
        if act in ("mac.open_url", "mac.open_file"):
            return "done", {"opened": True}, b"", None
        if act == "mac.tell":
            return "done", {"answer": (a.get("options") or [None])[0]}, b"", None
        # wave 2 (ORCH-4580): a watched session; `self.owner_moved` stops it as the person's mouse would
        if act == "mac.session":
            self.session = {"sid": "ms_" + "A" * 26, "apps": a["apps"], "steps": []}
            return (
                "done",
                {"sid": self.session["sid"], "ends_ms": 4_000_000_000_000, "apps": a["apps"]},
                b"",
                None,
            )
        if act in ("mac.control", "mac.screen_read", "mac.session_end"):
            s = getattr(self, "session", None)
            if not s or a.get("sid") != s["sid"]:
                return "refused", {}, b"", "no_session"
            if getattr(self, "owner_moved", False):
                self.session = None
                return "refused", {}, b"", "stopped_owner_input"
            if act == "mac.session_end":
                self.session = None
                return "done", {"ended": True}, b"", None
            screen = {
                "app": "Numbers",
                "window": "Offer",
                "items": [{"el": "e1", "role": "AXButton", "title": "Save"}],
            }
            if act == "mac.screen_read":
                return "done", screen, b"", None
            s["steps"].extend(a["steps"])
            out = {"done": len(a["steps"])}
            if a.get("read_after"):
                out["screen"] = screen
            return "done", out, b"", None
        return "failed", {}, b"", "unknown"

    def result(
        self, outer: dict, status: str, obj: dict, file: bytes, reason: str | None
    ) -> tuple[dict, bytes | None]:
        """(the signed result envelope, the sealed file to upload first or None). Returns sealed inline when small."""
        ws = outer["from"]
        rid = mc.new_id("ma_")
        m = {
            "v": 1,
            "id": rid,
            "from": self.id,
            "to": ws,
            "type": "mac_result",
            "reply_to": outer["id"],
            "status": status,
            "created_ms": int(time.time() * 1000),
            "decided": "rule",
        }
        if reason and status != "done":
            m["reason"] = reason
        blob = None
        if status in ("done", "failed"):
            sealed = mc.seal(
                self.ws_seal[ws], mc.seal_info("res", rid, self.id, ws, outer["action"]), obj, file
            )
            if len(sealed) <= mc.INLINE_MAX:
                m["sealed"] = {"inline": b64(sealed)}
            else:
                blob = sealed
                m["sealed"] = {
                    "blob_id": "PENDING",
                    "size": len(sealed),
                    "sha256": hashlib.sha256(sealed).hexdigest(),
                }
        return m, blob

    def sign_result(self, m: dict) -> dict:
        return mc.envelope_v2(self.sign, "msg", mc.compact(m))


def verify_ws(env: dict, purpose: str, pub: bytes) -> dict:
    """A workspace's Ed25519 (sig_v 1) envelope, as the Mac checks it: key id, signature, strict JSON."""
    assert env["sig_v"] == 1 and env["key_id"] == msgsig.key_id(pub)
    signed = msgsig.b64url_decode_strict(env["signed"])
    Ed25519PublicKey.from_public_bytes(pub).verify(
        msgsig.b64url_decode_strict(env["sig"]), mc.sig_input(purpose, signed)
    )
    return msgsig.read_strict_json(signed)


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True)
