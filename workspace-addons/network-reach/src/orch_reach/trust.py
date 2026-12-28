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
