"""This computer's keys, and the message signatures of contracts/reach.md §3: who sent a request, and proof of an answer.

The pieces are the core's own (orch.msgsig, orch.p256seal); here is only which of them reach uses."""

from __future__ import annotations

from orch import msgsig
from orch import p256seal as mc

from . import wire


def new_keys(now_ms: int) -> dict:
    return {
        "sign_private": msgsig.b64url(mc.private_bytes(mc.new_seal_key())),
        "seal": [{"private": msgsig.b64url(mc.private_bytes(mc.new_seal_key())), "created_ms": now_ms}],
    }


def _private(text: str):
    return mc.private_from_bytes(msgsig.b64url_decode_strict(text))


def seal_keys(k: dict) -> list:
    return [_private(x["private"]) for x in k.get("seal", [])]


def public(k: dict) -> dict:
    return {
        "key": mc.pub33(_private(k["sign_private"])),
        "seal": mc.pub65(seal_keys(k)[0]),
        "seal_ms": k["seal"][0]["created_ms"],
    }


def read_request(env: object, k: dict) -> dict:
    """What the one checked workspace signed for this computer, or wire.Bad."""
    ws = k.get("workspace") or {}
    if not ws.get("checked"):
        raise wire.Bad("no_workspace", "no workspace is checked here")
    key = msgsig.b64url_decode_strict(ws["sign_key"])
    try:
        e = msgsig.read_envelope(env)
    except msgsig.SigError as x:
        raise wire.Bad(x.code, "not a message of a workspace") from None
    if e.key_id != msgsig.key_id(key) or not msgsig.verify_raw(key, mc.sig_input("msg", e.signed), e.sig):
        raise wire.Bad("bad_signature", "not from the workspace you checked")
    try:
        m = msgsig.read_strict_json(e.signed)
    except ValueError:
        raise wire.Bad("bad_json", "cannot be read") from None
    if not wire.fits("request", m):
        raise wire.Bad("bad_field", "not a message this computer knows")
    if m["from"] != ws["id"] or m["to"] != k["device"]:
        raise wire.Bad("wrong_to", "meant for another computer")
    return m


def answer(k: dict, r: dict) -> dict:
    return mc.envelope_v2(_private(k["sign_private"]), "msg", mc.compact(r))


# ------------------------------------------------------------------ seal keys: a new one each day (mac.md §1)

SEAL_KEEP_MS = 3 * wire.DAY_MS  # an answer waits at most a day at the relay


def fresh_seal(keys: list[dict], now_ms: int) -> list[dict]:
    """The seal keys, newest first, with a new one when the newest is a day old. An old one still opens what was
    sealed to it before the other side knew the new one."""
    if keys and 0 <= now_ms - keys[0]["created_ms"] < wire.DAY_MS:
        return keys
    new = {"private": msgsig.b64url(mc.private_bytes(mc.new_seal_key())), "created_ms": now_ms}
    return [new, *(k for k in keys if now_ms - k["created_ms"] < SEAL_KEEP_MS)]


def computer_statement(k: dict) -> dict:
    p = public(k)
    m = {"v": 1, "device": k["device"], "seal": msgsig.b64url(p["seal"]), "created_ms": p["seal_ms"]}
    return mc.envelope_v2(_private(k["sign_private"]), "seal-key", mc.compact(m))


def computer_seal(env: object, sign_key: bytes, device: str) -> tuple[str, int]:
    """(seal key, its time) this computer's sign key vouches for, or wire.Bad."""
    m = mc.verify_v2(env, "seal-key", sign_key)
    return msgsig.b64url(mc.mac_seal_statement_ok(m, device)), m["created_ms"]


def _of_workspace(env: object, purpose: str, sign_key: bytes) -> dict:
    try:
        e = msgsig.read_envelope(env)
        m = msgsig.read_strict_json(e.signed)
    except (msgsig.SigError, ValueError):
        raise wire.Bad("bad_field", "not a message of a workspace") from None
    good = e.key_id == msgsig.key_id(sign_key)
    if not good or not msgsig.verify_raw(sign_key, mc.sig_input(purpose, e.signed), e.sig):
        raise wire.Bad("bad_signature", "not from the workspace you checked")
    return m


def workspace_seal(env: object, sign_key: bytes, ws: str) -> tuple[str, int]:
    m = _of_workspace(env, "seal-key", sign_key)
    ms, seal = m.get("created_ms"), m.get("seal")
    if set(m) != {"v", "ws", "name", "seal", "created_ms"} or m["ws"] != ws or type(ms) is not int:
        raise wire.Bad("bad_field", "seal key")
    try:
        mc.load_pub65(msgsig.b64url_decode_strict(seal))
    except (TypeError, ValueError):
        raise wire.Bad("bad_field", "seal key") from None
    return seal, ms


# ------------------------------------------------------------------ the two codes (contracts/reach-link.md §3)


def step_ok(m: dict, step: str, frm: str, to: str) -> bool:
    """Is this the step of the key check that is awaited, from the one to the other?"""
    want = {"v", "id", "from", "to", "type", "round", "step", "value", "created_ms"}
    if step == "nonce":
        want.add("expires_ms")
    return (
        set(m) == want
        and (m["v"], m["type"], m["step"], m["from"], m["to"]) == (1, "reach_check", step, frm, to)
        and mc.is_id("rk_", m["id"])
        and mc.is_id("kr_", m["round"])
        and type(m["created_ms"]) is int
        and _value(m) is not None
    )


def _value(m: dict) -> bytes | None:
    try:
        raw = msgsig.b64url_decode_strict(m["value"])
    except (TypeError, ValueError):
        return None
    return raw if len(raw) == 32 else None


def step(frm: str, to: str, rnd: str, name: str, value: bytes, now_ms: int) -> dict:
    m = {
        "v": 1, "id": mc.new_id("rk_"), "from": frm, "to": to, "type": "reach_check", "round": rnd, "step": name,
        "value": msgsig.b64url(value), "created_ms": now_ms,
    }  # fmt: skip
    return {**m, "expires_ms": now_ms + wire.LIFE_MS} if name == "nonce" else m


def nonce_of(env: object, sign_key: bytes, rnd: str, ws: str, device: str) -> bytes | None:
    """The workspace's step of this round, or None for anything else."""
    try:
        m = _of_workspace(env, "msg", sign_key)
    except wire.Bad:
        return None
    return _value(m) if step_ok(m, "nonce", ws, device) and m["round"] == rnd else None


def computer_step(env: object, sign_key: bytes, device: str, ws: str) -> tuple[str, str, bytes, int]:
    """(round, commit or reveal, value, time) of the computer's step, or wire.Bad."""
    m = mc.verify_v2(env, "msg", sign_key)
    if not any(step_ok(m, s, device, ws) for s in ("commit", "reveal")):
        raise wire.Bad("bad_field", "step")
    return m["round"], m["step"], _value(m), m["created_ms"]


def codes(rnd: str, ws_key: bytes, computer_key: bytes, nm: bytes, nw: bytes) -> tuple[str, str]:
    t = mc.check_transcript(rnd, ws_key, computer_key, nm, nw)
    return mc.check_code("A", t), mc.check_code("B", t)


def action_of(env: object) -> str | None:
    """What a waiting envelope says it is, unchecked: only to decide who looks at it. None: a step of the key check."""
    try:
        m = msgsig.read_strict_json(msgsig.b64url_decode_strict(env["signed"]))  # type: ignore[index]
    except (KeyError, TypeError, ValueError):
        return ""
    return None if m.get("type") == "reach_check" else str(m.get("action"))
