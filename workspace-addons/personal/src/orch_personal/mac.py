"""This Mac: the workspace side of "Companion uses my Mac", wave 1 (ORCH-4452, design note ORCH-4449).

A helper asks the person's Mac for something (a screenshot, a file, open a link). This module seals the request to
the Mac's seal key, signs it with the workspace's key and hands it to the relay; it takes the Mac's signed answer,
opens it with the workspace's own seal key and puts what came back on the helper's ticket. Contracts:
mac.md §2, relay-api.md "A person's Mac", mac.md §1, msgsig.md "Version 2".

Rules built here (the relay and the Mac check theirs):
- Off until the person turns This Mac on (`orch personal add mac`); a second lock per action, both must say yes.
- Only a Mac whose sign key the person checked with the two codes is ever sent anything or believed.
- `ticket` and `run` in the sealed part come from the helper's own run, never from its arguments: ORCH_TICKET and
  ORCH_RUN only say which run it is, and the claim orch keeps must be of the session this command runs in (ORCH-5174).
- Every request is stored with its final signed bytes (and sealed file) before the first send; a retry resends
  exactly those bytes.
- The relay's `not_delivered` is a hint only; a request stays open for a signed answer for 10 minutes.
- What came from the Mac stays on the workspace: each file is noted in orch.macheld, so orch never sends it through
  the relay again.
- The workspace's seal key changes every 24 hours; an old private key goes when no open request needs it.

State: `.orch/addons/personal/mac/state.json` (plain JSON) and `.orch/secrets/mac-seal.json` (the private seal
keys, never synced).
"""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import json
import os
import re
import time
from pathlib import Path

from . import maccrypto as mc
from . import store
from .store import Refused

DAY_MS = 24 * 3600 * 1000
LIFE_MS = 120_000  # a request waits 2 minutes for the Mac
OPEN_MS = 10 * 60_000  # a request stays open for a signed answer this long after sending
CARD_MS = 5 * 60_000  # an ask card on the Mac waits at most this long once taken
ROUND_MS = 10 * 60_000  # a key check, from its first step to code B, takes at most 10 minutes
CHECKS_PER_HOUR = 5  # key checks started for this workspace, whatever Mac the relay names (mac.md §1.2)
HOUR_MS = 3600 * 1000
RETRY_SECS = 5  # between two tries to fetch a result's file
RESULTS_MAX = 50  # answers in one list (relay-api.md)
RESULTS_BYTES = 16 * 1024 * 1024  # 50 answers with an inline part each stay well under this
PER_MINUTE, PER_DAY = 30, 300  # counted here too (relay-api.md limits)

ACTIONS = {
    # action: (label for the person, changes something on the Mac, reads something from the Mac)
    "mac.status": ("Am I there", False, False),
    "mac.screenshot": ("Screenshot", False, True),
    "mac.whats_open": ("What is open", False, True),
    "mac.open_url": ("Open a link", True, False),
    "mac.open_file": ("Open a file or app", True, False),
    "mac.files_list": ("Read files", False, True),
    "mac.files_find": ("Read files", False, True),
    "mac.files_read": ("Read files", False, True),
    "mac.files_get": ("Get a file", False, True),
    "mac.files_put": ("Put a file", True, False),
    "mac.clipboard_set": ("Clipboard", True, False),
    "mac.clipboard_get": ("Clipboard", False, True),
    "mac.tell": ("Tell me", True, False),
    # wave 2 (ORCH-4580): only inside a watched session the person allowed on the Mac
    "mac.session": ("Mouse and keyboard", True, False),
    "mac.control": ("Mouse and keyboard", True, True),
    "mac.screen_read": ("Mouse and keyboard", False, True),
    "mac.session_end": ("Mouse and keyboard", True, False),
}
# steps and reads count in their own relay bucket (relay-api.md mac-limits ctl_*), session_end in none
SESSION_STEPS = ("mac.control", "mac.screen_read")
# the second lock: one switch per feature (the Personal page shows these; ORCH-4453)
FEATURES = {
    "status": ("mac.status",),
    "screenshot": ("mac.screenshot",),
    "whats_open": ("mac.whats_open",),
    "open_url": ("mac.open_url",),
    "open_file": ("mac.open_file",),
    "files_read": ("mac.files_list", "mac.files_find", "mac.files_read"),
    "files_get": ("mac.files_get",),
    "files_put": ("mac.files_put",),
    "clipboard": ("mac.clipboard_set", "mac.clipboard_get"),
    "tell": ("mac.tell",),
    "control": ("mac.session", "mac.control", "mac.screen_read", "mac.session_end"),
}
# the second lock is off until the person turns these on here (the others are on until turned off)
OFF_BY_DEFAULT = ("control",)
NOT_KNOWN = "Your Mac did not answer; it is not known whether it ran."
DONT_RESEND = " Do not send it again on your own; ask the person first."
FROM_MAC = "from This Mac"


# ---------------------------------------------------------------- files and lock


def _dir(root: Path) -> Path:
    d = store.base(root) / "mac"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _state_path(root: Path) -> Path:
    return _dir(root) / "state.json"


def _empty() -> dict:
    return {
        "v": 1,
        "macs": {},
        "rounds": {},
        "requests": {},
        "sent": [],
        "check_starts": [],
        "seal_published_ms": 0,
    }


def load(root: Path) -> dict:
    try:
        d = json.loads(_state_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty()
    if not isinstance(d, dict) or d.get("v") != 1:
        return _empty()
    for k, v in _empty().items():
        d.setdefault(k, v)
    return d


def save(root: Path, st: dict) -> None:
    store._atomic_write(_state_path(root), json.dumps(st, ensure_ascii=False, indent=1))


@contextlib.contextmanager
def locked(root: Path):
    """One writer at a time (commands of several helpers and the page): a file lock, then the state. Saved
    only when the block ends without an error."""
    from orch import procs

    with procs.file_lock(_dir(root) / ".lock", wait=120) as got:
        if not got:
            raise Refused("This Mac is busy with another helper's request. Try again in a minute.")
        st = load(root)
        yield st
        save(root, st)


def _now_ms() -> int:
    return int(time.time() * 1000)


# ---------------------------------------------------------------- the relay


def _relay():
    from orch import relay

    return relay


def _call(root: Path, method: str, path: str, body=None, timeout: float = 60, limit: int | None = None):
    """A relay call; bodies are sealed or ids only, so they go without a second scan (the plaintext was scanned
    before it was sealed, R5.2)."""
    from orch.errors import Refused as CoreRefused

    try:
        return _relay()._call(root, method, path, body, timeout, limit)
    except CoreRefused as e:
        err = Refused(str(e))
        err.status = getattr(e, "status", None)
        raise err from None


def _ws_id(root: Path) -> str:
    try:
        return _relay()._cfg(root)["workspace"]
    except Exception:  # noqa: BLE001 - not connected: one plain sentence
        raise Refused("This workspace is not connected to a relay, so it cannot reach your Mac.") from None


def _ws_sign_key(root: Path) -> bytes:
    from orch import signkey

    pub = signkey.public_key(root)
    if pub is None:
        raise Refused("This workspace has no signing key yet. Run: orch relay key")
    return pub


def _sign_v1(root: Path, purpose: str, data: bytes) -> dict:
    from orch import msgsig, signkey

    pub = _ws_sign_key(root)
    sig = signkey.sign_bytes(root, mc.sig_input(purpose, data))
    return {
        "sig_v": 1,
        "key_id": msgsig.key_id(pub),
        "signed": msgsig.b64url(data),
        "sig": msgsig.b64url(sig),
    }


# ---------------------------------------------------------------- the part and its switches


def part(root: Path) -> dict:
    return store.part(root, "mac")


def feature_on(p: dict, feature: str) -> bool:
    """The second lock: on until the person turns it off, except the ones in OFF_BY_DEFAULT."""
    on = (p.get("features") or {}).get(feature)
    return on is True if feature in OFF_BY_DEFAULT else on is not False


def feature_of(action: str) -> str:
    for f, acts in FEATURES.items():
        if action in acts:
            return f
    raise Refused(f"There is no Mac action {action}.")


def set_on(root: Path, on: bool) -> dict:
    """Tell the relay This Mac is on or off for this workspace (Personal's add / remove)."""
    r = _call(root, "PUT", "/v1/mac/on", {"on": bool(on)})[1] or {}
    if on:
        with contextlib.suppress(Refused):
            ensure_seal_key(root)
    return r


def set_feature(root: Path, feature: str, on: bool) -> dict:
    if feature not in FEATURES:
        raise Refused(f"Features: {', '.join(FEATURES)}.")

    def apply(data: dict) -> None:
        p = data["parts"].get("mac")
        if not p:
            raise Refused("Turn This Mac on first: orch personal add mac")
        p.setdefault("features", {})[feature] = bool(on)

    return store.update_settings(root, apply)["parts"]["mac"]


# ---------------------------------------------------------------- the workspace's seal key


def _seal_file(root: Path) -> Path:
    from orch import net

    return net.secrets_dir(root) / "mac-seal.json"


def _seal_keys(root: Path) -> list[dict]:
    from orch import net

    d = net.read_json(_seal_file(root), {})
    keys = d.get("keys") if isinstance(d, dict) else None
    return [k for k in keys or [] if isinstance(k, dict) and {"d", "pub", "created_ms"} <= k.keys()]


def _save_seal_keys(root: Path, keys: list[dict]) -> None:
    from orch import net

    net.write_json(_seal_file(root), {"keys": keys}, private=True)


def _ws_name(root: Path) -> str:
    name = ""
    with contextlib.suppress(Exception):
        name = str((_relay()._cfg(root) or {}).get("name") or "")
    if not name:
        with contextlib.suppress(Exception):
            name = str(_relay().whoami(root).get("name") or "")
    name = "".join(c for c in name if c.isprintable()).strip()[:80]
    return name or root.name[:80] or "workspace"


@contextlib.contextmanager
def _seal_lock(root: Path):
    """One maker of seal keys at a time: two helpers at the daily change would each make a key and the last save
    would drop the other's private key (review of ORCH-4452). Taken before the state lock, never inside it."""
    from orch import procs

    with procs.file_lock(_dir(root) / ".seal.lock", wait=120) as got:
        if not got:
            raise Refused("This Mac is busy with another helper's request. Try again in a minute.")
        yield


def ensure_seal_key(root: Path, now_ms: int | None = None) -> dict:
    """The newest seal key, made and published when there is none or it is a day old. Old private keys go when
    no open request was sent before the next key came."""
    with _seal_lock(root):
        return _ensure_seal_key(root, now_ms)


def _ensure_seal_key(root: Path, now_ms: int | None) -> dict:
    now = now_ms or _now_ms()
    keys = sorted(_seal_keys(root), key=lambda k: k["created_ms"])
    fresh = keys and now - keys[-1]["created_ms"] < DAY_MS
    if not fresh:
        sk = mc.new_seal_key()
        keys.append({"d": mc.private_bytes(sk).hex(), "pub": mc.pub65(sk).hex(), "created_ms": now})
    st_ = load(root)
    opened = [r["at_ms"] for r in st_["requests"].values() if r.get("state") in WAITING]
    keep = [keys[-1]]
    for i, k in enumerate(keys[:-1]):
        nxt = keys[i + 1]["created_ms"]
        if any(at < nxt + CARD_MS for at in opened) or now - nxt < OPEN_MS + CARD_MS:
            keep.append(k)  # an answer may still be sealed to it
    keep.sort(key=lambda k: k["created_ms"])
    _save_seal_keys(root, keep)
    newest = keep[-1]
    if st_.get("seal_published_ms") != newest["created_ms"]:
        statement = {
            "v": 1,
            "ws": _ws_id(root),
            "name": _ws_name(root),
            "seal": mc.msgsig.b64url(bytes.fromhex(newest["pub"])),
            "created_ms": newest["created_ms"],
        }
        env = _sign_v1(root, "seal-key", mc.compact(statement))
        try:
            _call(root, "PUT", "/v1/mac/seal-key", {"envelope": env})
            with locked(root) as s2:
                s2["seal_published_ms"] = newest["created_ms"]
        except Refused as e:
            if getattr(e, "status", None) != 409:  # 409 stale: a newer one is there already
                raise
    return newest


WAITING = ("open", "not_delivered", "no_answer")  # a signed answer may still come for these


def _open_with_seal_keys(root: Path, info: bytes, sealed: bytes) -> bytes:
    for k in sorted(_seal_keys(root), key=lambda k: -k["created_ms"]):
        try:
            return mc.open_sealed(mc.private_from_bytes(bytes.fromhex(k["d"])), info, sealed)
        except mc.Bad:
            continue
    raise mc.Bad("does_not_open")


# ---------------------------------------------------------------- the person's Macs


def _b64d(s) -> bytes:
    from orch import msgsig

    return msgsig.b64url_decode_strict(s)


def refresh_devices(root: Path, st: dict) -> list[dict]:
    """GET /v1/mac/devices into the state: a changed sign key is unchecked at once; the seal key of a Mac is
    taken only when its sign key signed it and it is newer than the one held."""
    got = _call(root, "GET", "/v1/mac/devices")[1] or {}
    st["switch"] = {k: got.get(k) for k in ("on", "workspace_on")}
    seen = []
    for d in got.get("items") or []:
        mid = d.get("id")
        sk = (d.get("sign_key") or {}).get("public_key")
        if (
            not isinstance(mid, str)
            or not re.fullmatch(r"ph_[A-Za-z0-9]{10}", mid)
            or not isinstance(sk, str)
        ):
            continue
        try:
            pub = _b64d(sk)
            mc.load_pub33(pub)
        except (ValueError, mc.Bad):
            continue
        m = st["macs"].setdefault(mid, {})
        if m.get("sign_key") != sk:
            if m.get("checked") or m.get(
                "changed_ms"
            ):  # a checked Mac now shows another key: the page says so
                m["was"] = m.get("was") or m.get("fingerprint")
                m["was_checked_at"] = m.get("was_checked_at") or m.get("checked_at")
                m["changed_ms"] = _now_ms()
            m.update({"sign_key": sk, "checked": False, "checked_at": None, "seal": None, "seal_ms": 0})
        m.update(
            {
                "name": "".join(c for c in str(d.get("name") or "Mac") if c.isprintable())[:60],
                "fingerprint": mc.fingerprint(pub),
                "online": bool(d.get("online")),
                "ticked": bool(d.get("ticked")),
                "last_seen": d.get("last_seen"),
                "listed": True,
            }
        )
        if d.get("seal"):
            with contextlib.suppress(mc.Bad, ValueError):
                stmt = mc.verify_v2(d["seal"], "seal-key", pub)
                seal = mc.mac_seal_statement_ok(stmt, mid)
                if stmt["created_ms"] > int(m.get("seal_ms") or 0):
                    m["seal"], m["seal_ms"] = mc.msgsig.b64url(seal), stmt["created_ms"]
        seen.append(mid)
    for mid, m in st["macs"].items():
        if mid not in seen:
            m["listed"] = False
    return [dict(st["macs"][i], id=i) for i in seen]


def _pick(st: dict, want: str | None) -> tuple[str, dict]:
    cands = [(i, m) for i, m in st["macs"].items() if m.get("listed")]
    if want:
        cands = [(i, m) for i, m in cands if want in (i, m.get("name"))]
    if not cands:
        raise Refused(
            "No Mac of yours reaches this workspace now. On the Mac: sign in to orch Companion and tick this "
            "workspace; the relay admin must also allow it."
        )
    if len(cands) > 1:
        names = ", ".join(m.get("name") or i for i, m in cands)
        raise Refused(f"More than one Mac reaches this workspace ({names}). Say which one with --mac <name>.")
    return cands[0]


# ---------------------------------------------------------------- the key check (mac.md §1.2)


def _checks_wait(st: dict, now: int) -> int | None:
    """None, or the seconds until another key check may start here."""
    st["check_starts"] = [t for t in st["check_starts"] if isinstance(t, int) and abs(now - t) < HOUR_MS]
    if len(st["check_starts"]) < CHECKS_PER_HOUR:
        return None
    return max(1, (min(st["check_starts"]) + HOUR_MS - now) // 1000 + 1)


def _on_check(root: Path, st: dict, item: dict) -> None:
    """A Mac's `mac_check` step: commit -> answer with our nonce; reveal -> codes A and B for the person.

    One guess per round holds only when rounds are few (security review ORCH-4690): a relay that could open
    many would show the person the one whose code fits. So one round is open at a time in this workspace (not
    per Mac: the relay says which Macs exist), a newer one ends it, and only a few start in an hour."""
    mid = item.get("from")
    m = st["macs"].get(mid)
    if not m or not m.get("sign_key"):
        return
    pub = _b64d(m["sign_key"])
    msg = mc.verify_v2(item.get("envelope"), "msg", pub)
    if msg.get("type") != "mac_check" or msg.get("from") != mid or msg.get("to") != _ws_id(root):
        return
    rid, step = msg.get("round"), msg.get("step")
    if not mc.is_id("kr_", rid):
        return
    made = msg.get("created_ms")
    if not isinstance(made, int) or abs(_now_ms() - made) > ROUND_MS:
        return  # an old step the relay kept: no round, no code
    value = _b64d(msg.get("value"))
    if len(value) != 32:
        return
    rounds = st["rounds"]
    if step == "commit":
        if rid in rounds:
            return  # one commit per round
        now = _now_ms()
        if _checks_wait(st, now):
            return  # no nonce, and the round that is open stays as it is
        st["check_starts"].append(
            now
        )  # counted before the send: a relay that says it failed may have the nonce
        for old in rounds.values():
            if old.get("state") in ("commit", "codes"):
                old.update({"state": "failed", "why": "A newer key check was started."})
        nw = os.urandom(32)
        rounds[rid] = {
            "mac": mid,
            "commit": value.hex(),
            "nw": nw.hex(),
            "at_ms": now,
            "state": "commit",
        }
        _send_locked(
            root,
            st,
            mid,
            "mac.check",
            {"round": rid, "nw": mc.msgsig.b64url(nw)},
            ticket=None,
            run="",
            check=True,
        )
    elif step == "reveal":
        r = rounds.get(rid)
        if not r or r["mac"] != mid or r["state"] != "commit" or not _round_fresh(r):
            return
        ws_key = _ws_sign_key(root)
        if mc.check_commit(rid, pub, ws_key, value).hex() != r["commit"]:
            r["state"] = "failed"
            r["why"] = "The Mac's answer did not fit its first step. Start the check again on the Mac."
            return
        t = mc.check_transcript(rid, ws_key, pub, value, bytes.fromhex(r["nw"]))
        r.update(
            {
                "state": "codes",
                "code_a": mc.check_code("A", t),
                "code_b": hashlib.sha256(b"orch-mac-b" + mc.check_code("B", t).encode()).hexdigest(),
                "sign_key": m["sign_key"],
            }
        )


def _round_fresh(r: dict) -> bool:
    return 0 <= _now_ms() - (r.get("at_ms") or 0) < ROUND_MS


def pending_code(st: dict) -> dict | None:
    """The round that waits for the person: code A to type on the Mac, then code B here."""
    rounds = [(k, v) for k, v in st["rounds"].items() if isinstance(v, dict)]
    for rid, r in sorted(rounds, key=lambda kv: -(kv[1].get("at_ms") or 0)):
        if not r.get("mac") or not r.get("code_a"):
            continue
        if r.get("state") == "codes" and _round_fresh(r):
            m = st["macs"].get(r["mac"]) or {}
            return {
                "round": rid,
                "mac": r["mac"],
                "name": m.get("name"),
                "code_a": r["code_a"],
                "until_ms": r["at_ms"] + ROUND_MS,
            }
    return None


def check_code_b(root: Path, code: str) -> dict:
    """The person types code B from the Mac. Only then the Mac's sign key counts for this workspace."""
    code = re.sub(r"\s", "", code or "")
    if not re.fullmatch(r"\d{6}", code):
        raise Refused("Code B has six digits. Type the code your Mac shows.")
    fail = None
    with locked(root) as st:  # a refusal is raised after the lock, so the spent round is saved
        p = pending_code(st)
        if not p:
            fail = (
                "No key check waits here. On the Mac, tick this workspace in orch Companion; then this workspace "
                "shows code A: orch personal mac status"
            )
            wait = _checks_wait(st, _now_ms())
            if wait:
                fail = (
                    f"Too many key checks were started in the last hour. Try again in {wait // 60 + 1} min."
                )
        else:
            r = st["rounds"][p["round"]]
            m = st["macs"][r["mac"]]
            if hashlib.sha256(b"orch-mac-b" + code.encode()).hexdigest() != r["code_b"]:
                r.update({"state": "failed", "why": "Code B did not match."})
                fail = "The code does not match. Nothing was changed. Start the check again on the Mac."
            elif m.get("sign_key") != r["sign_key"]:
                r.update({"state": "failed", "why": "The Mac's key changed during the check."})
                fail = "The Mac's key changed during the check. Start the check again on the Mac."
            else:
                r["state"] = "done"
                m.update({"checked": True, "checked_at": _now_ms()})
                for k in ("was", "was_checked_at", "changed_ms"):
                    m.pop(k, None)
                out = {
                    "mac": r["mac"],
                    "name": m.get("name"),
                    "fingerprint": m.get("fingerprint"),
                    "checked": True,
                }
    if fail:
        raise Refused(fail)
    return out


# ---------------------------------------------------------------- sending


def _count_ok(st: dict, mid: str, now: int) -> int | None:
    """None, or the seconds to wait (30 a minute, 300 a day for this workspace and Mac)."""
    times = [t for t in st["sent"] if isinstance(t, list) and t[0] == mid and now - t[1] < DAY_MS]
    st["sent"] = [t for t in st["sent"] if isinstance(t, list) and now - t[1] < DAY_MS]
    last_min = [t[1] for t in times if now - t[1] < 60_000]
    if len(last_min) >= PER_MINUTE:
        return max(1, (min(last_min) + 60_000 - now) // 1000 + 1)
    if len(times) >= PER_DAY:
        return max(60, (min(t[1] for t in times) + DAY_MS - now) // 1000 + 1)
    return None


def _out_path(root: Path, rid: str) -> Path:
    d = _dir(root) / "out"
    d.mkdir(exist_ok=True)
    return d / f"{rid}.oms"


def _sweep_out(root: Path, st: dict) -> None:
    """Remove sealed request files no stored request names (the upload or the relay refused it). Only under the
    state lock: a file is written there, just before its request is stored."""
    d = _dir(root) / "out"
    if not d.is_dir():
        return
    for p in d.glob("*.oms"):
        if p.stem not in st["requests"]:
            with contextlib.suppress(OSError):
                p.unlink()


def _send_locked(
    root: Path,
    st: dict,
    mid: str,
    action: str,
    args: dict,
    *,
    ticket: dict | None,
    run: str,
    file: bytes = b"",
    check: bool = False,
) -> dict:
    m = st["macs"].get(mid) or {}
    if not check and not m.get("checked"):
        raise Refused(
            f"{m.get('name') or 'Your Mac'} is not checked yet. Tick this workspace in orch Companion on the Mac, "
            "type code A there and code B here: orch personal mac check <code B>"
        )
    if not m.get("seal"):
        raise Refused("Your Mac has not sent its seal key yet. Open orch Companion on the Mac and try again.")
    now = _now_ms()
    # not in the request limits (relay-api.md): cancel, check, session_end; steps have the relay's own bucket
    counted = action not in ("mac.cancel", "mac.check", "mac.session_end") and action not in SESSION_STEPS
    if counted:
        wait = _count_ok(st, mid, now)
        if wait:
            raise Refused(f"Too many requests to your Mac; wait {wait} s.")
    ws = _ws_id(root)
    rid = mc.new_id("mq_")
    plain = {"v": 1, "ticket": ticket or {"id": "", "title": ""}, "run": run or "", "args": args}
    sealed = mc.seal(_b64d(m["seal"]), mc.seal_info("req", rid, ws, mid, action), plain, file)
    rec: dict = {
        "mac": mid,
        "action": action,
        "at_ms": now,
        "state": "open",
        "ticket": (ticket or {}).get("id"),
    }
    if len(sealed) <= mc.INLINE_MAX + 4 + mc.ENC_LEN + mc.TAG_LEN:
        sealed_field: dict = {"inline": mc.msgsig.b64url(sealed)}
    else:
        p = _out_path(root, rid)  # when a step below refuses, no request is stored and _sweep_out removes it
        p.write_bytes(sealed)  # kept before the first send: a retry uploads the same bytes
        up = _call(root, "POST", "/v1/mac/blobs", sealed, 300)[1] or {}
        if up.get("sha256") != hashlib.sha256(sealed).hexdigest() or up.get("size") != len(sealed):
            raise Refused("The relay did not keep the file as sent. Try again.")
        sealed_field = {"blob_id": up["blob_id"], "size": up["size"], "sha256": up["sha256"]}
        rec["blob"] = str(p.name)
    outer = {
        "v": 1,
        "id": rid,
        "from": ws,
        "to": mid,
        "type": "mac",
        "action": action,
        "created_ms": now,
        "expires_ms": now + LIFE_MS,
        "sealed": sealed_field,
    }
    rec["envelope"] = _sign_v1(root, "msg", mc.compact(outer))
    st["requests"][rid] = rec  # stored before the first send
    if counted:
        st["sent"].append([mid, now])
    _post(root, st, rid)
    return {"id": rid, **rec}


def _post(root: Path, st: dict, rid: str) -> None:
    rec = st["requests"][rid]
    try:
        _call(root, "POST", "/v1/mac/requests", {"envelope": rec["envelope"]})
        rec["posted"] = True
    except Refused as e:
        status = getattr(e, "status", None)
        if status is None:
            rec["posted"] = False  # no answer: resent as the same bytes by the next collect
            return
        rec["state"] = "refused_relay"
        rec["why"] = str(e)
        raise


NOT_YOUR_RUN = (
    "This is not the ticket this helper works on, so your Mac is not asked. Ask from the helper that orch "
    "started on the ticket."
)


def _inside(rec: dict, parents: set[int] | None) -> bool:
    """One of the claim's own processes (the wrapper, the agent, or the session that claimed the ticket by hand) is a
    parent of this command, with the start time the claim noted (a pid alone could be a reused one)."""
    from orch import procs, runs

    for pid_key, started_key in (
        ("pid", "pid_started"),
        ("agent_pid", "agent_pid_started"),
        ("claimant_pid", "claimant_started"),
    ):
        pid, started = rec.get(pid_key), rec.get(started_key)
        if isinstance(pid, int) and started and pid in (parents or ()):
            now = procs.pid_started(pid)
            if now and runs.same_start(now, started):
                return True
    return False


def _own_run(root: Path, tid: str, run: str, helper: bool) -> str:
    """The run id orch recorded for `tid`, when this command runs inside that run: any shell can set or clear
    ORCH_TICKET, ORCH_RUN and the variables that mark a helper, so the process parents decide. A person at a terminal
    is inside no run: any ticket, no run id. Where the parents cannot be read (Windows), a helper's named run must
    still be the ticket's live one."""
    from orch import record_hook, runs

    parents = record_hook._ancestors()
    if not helper:
        for f in (runs.run_dir(root) / "tickets").glob("t_*.json"):
            rec = runs.read(root, f.stem)
            if rec and _inside(rec, parents):
                break
        else:
            return ""
    rec = runs.read(root, tid)
    if (
        not rec
        or runs.snapshot(root, rec=rec).state not in ("alive", "maybe-stale")
        or (run and rec.get("run") != run)
    ):
        raise Refused(NOT_YOUR_RUN)
    if (parents is None and run) or _inside(rec, parents):
        return rec["run"]
    raise Refused(NOT_YOUR_RUN)


def _ticket_of(root: Path, who) -> tuple[dict, str]:
    """(ticket {id, title}, run) from the helper's own run, never from its arguments."""
    tid = os.environ.get("ORCH_TICKET") or (who.ticket if who else None)
    run = os.environ.get("ORCH_RUN") or ""
    if not tid:
        raise Refused(
            "Ask your Mac from a ticket: start the helper on a ticket, or give --ticket <id> yourself."
        )
    if not re.fullmatch(r"t_[a-z0-9]{4,32}", tid):
        raise Refused(f"Ticket {tid} doesn't exist.")
    p = root / ".orch" / "tickets" / f"{tid}.json"
    try:
        t = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Refused(f"Ticket {tid} doesn't exist.") from None
    run = _own_run(root, tid, run, bool(who and who.helper))
    return {"id": tid, "title": str(t.get("title") or "")[:200]}, run


def send(root: Path, who, action: str, args: dict, *, file: bytes = b"", mac: str | None = None) -> dict:
    """One request from a helper (or the person) to the Mac. Checks this side's rules, then sends."""
    if action not in ACTIONS:
        raise Refused(f"There is no Mac action {action}.")
    p = part(root)
    feat = feature_of(action)
    # a session can always be ended, also after the person turned the switch off: ending only takes control away
    if not feature_on(p, feat) and action != "mac.session_end":
        raise Refused(
            f"{ACTIONS[action][0]} is turned off for helpers in This Mac. The person turns it on: "
            f"orch personal mac allow {feat} on"
        )
    ticket, run = _ticket_of(root, who)
    if action == "mac.session" and not (ticket or {}).get("id"):
        # a session belongs to one ticket: the Mac and this side find it by the ticket (security review ORCH-4663)
        raise Refused("A session needs a ticket: run it from a helper's ticket or give --ticket.")
    from orch import secretscan

    secretscan.refuse_if_secret_in(root, args, "request")  # what leaves is scanned before it is sealed (R5.2)
    if file:
        _relay().scan_blob(file, root=root, name=str(args.get("name") or ""))
    ensure_seal_key(root)
    with locked(root) as st:
        refresh_devices(root, st)
        mid, _m = _pick(st, mac)
        try:
            out = _send_locked(root, st, mid, action, args, ticket=ticket, run=run, file=file)
        except BaseException:
            _sweep_out(root, load(root))  # the state is not saved now, so neither may the sealed file stay
            raise
    store.log(root, "mac", f"asked the Mac: {ACTIONS[action][0]}", who.by if who else "", ticket["id"])
    return out


# ---------------------------------------------------------------- answers


BLOB_ID = re.compile(r"b_[a-z0-9]{16}")  # as the relay makes them (relay/src/mac.rs)


class _Later(Exception):
    """The relay did not hand out a result's file now (no answer, busy): the answer stays there for the next collect."""


def _fetch_blob(root: Path, blob_id: str, size: int) -> bytes:
    """The sealed file. `_Later` when trying again can help, `mc.Bad` when the relay says it is not there."""
    from orch import net
    from orch.errors import Refused as CoreRefused

    if not isinstance(blob_id, str) or not BLOB_ID.fullmatch(blob_id):
        raise mc.Bad("bad_field", "sealed.blob_id")  # it goes into the relay's address
    cfg = _relay()._cfg(root)
    try:
        _, raw = net.call(
            "GET", f"{cfg['url']}/v1/mac/blobs/{blob_id}", net.auth_headers(cfg), timeout=300, limit=size
        )
    except CoreRefused as e:
        status = getattr(e, "status", None)
        if status is None or status >= 500 or status in (401, 408, 429):
            raise _Later(str(e)) from None
        raise mc.Bad("download_refused") from None
    return raw


def _sealed_bytes(root: Path, sealed: dict) -> bytes:
    if set(sealed) == {"inline"}:
        return _b64d(sealed["inline"])
    if set(sealed) == {"blob_id", "size", "sha256"}:
        size = sealed["size"]
        overhead = len(mc.MAGIC) + mc.ENC_LEN + mc.TAG_LEN
        if type(size) is not int or not overhead <= size <= mc.FILE_MAX + overhead:
            raise mc.Bad("bad_field", "sealed.size")
        raw = _fetch_blob(root, sealed["blob_id"], size)
        if len(raw) != sealed["size"] or hashlib.sha256(raw).hexdigest() != sealed["sha256"]:
            raise mc.Bad("signed_mismatch")
        return raw
    raise mc.Bad("bad_field", "sealed")


def _on_result(root: Path, st: dict, item: dict) -> str | None:
    """A Mac's `mac_result`. Acted on only when signed by the checked sign key, from that Mac, for an open
    request of ours to it. Returns the request id it settled."""
    mid = item.get("from")
    m = st["macs"].get(mid)
    if not m or not m.get("checked"):
        return None
    msg = mc.verify_v2(item.get("envelope"), "msg", _b64d(m["sign_key"]))
    rid = msg.get("reply_to")
    rec = st["requests"].get(rid)
    if (
        msg.get("type") != "mac_result"
        or msg.get("from") != mid
        or msg.get("to") != _ws_id(root)
        or not rec
        or rec.get("mac") != mid
        or rec.get("state") not in WAITING
        or not mc.is_id("ma_", msg.get("id"))
    ):
        return None
    status = msg.get("status")
    if status not in ("done", "refused", "failed", "expired", "cancelled"):
        return None
    kept = None
    if "sealed" in msg and status in ("done", "failed"):
        try:
            raw = _sealed_bytes(root, msg["sealed"])
            info = mc.seal_info("res", msg["id"], mid, _ws_id(root), rec["action"])
            obj, file = mc.unframe(_open_with_seal_keys(root, info, raw))
        except (mc.Bad, ValueError, Refused) as e:
            # signed by the checked Mac, so it ran; only what it sent back cannot be read here
            status, kept = "unreadable", None
            rec["why"] = getattr(e, "code", None) or str(e)[:80]
        else:
            kept = _keep(root, rec, obj, file)  # files land on the ticket before the request is settled
    rec.update(
        {"state": status, "decided": msg.get("decided"), "reason": msg.get("reason"), "done_ms": _now_ms()}
    )
    if kept is not None:
        rec["result"] = kept
    if rec["action"] == "mac.session":
        _keep_session(st, rec)
    return rid


def _stamp() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d-%H%M%S")


def _attach(root: Path, rec: dict, name: str, data: bytes) -> str | None:
    """Put `data` from the Mac on the request's ticket and note it as kept on the workspace."""
    from orch import macheld, tickets

    tid = rec.get("ticket")
    if not tid or not data:
        return None
    macheld.add(root, data, name)  # before it is on the ticket: nothing can send it out in between
    by = "agent:personal-mac"
    try:
        res = tickets.attach(root, tid, name, data, by, originals=True)
        got = str(res.get("name") or name)
    except Exception as e:  # noqa: BLE001 - another kind of file: kept in the ticket's files folder as it is
        got = _keep_plain(root, rec, tid, name, data, str(e)[:200])
    if got:
        with contextlib.suppress(Exception):
            tickets.log(
                root, tid, f"{got}: {FROM_MAC}, kept on the workspace (never sent through the relay).", by
            )
    return got


def _keep_plain(root: Path, rec: dict, tid: str, name: str, data: bytes, err: str) -> str | None:
    """A file kind `orch ticket attach` does not take (a zip, a Keynote file): written as it is into the
    ticket's artifacts folder (it shows on the ticket by itself), never over another file, no link followed."""
    d = root / ".orch" / "tickets" / tid / "artifacts"
    for p in (root / ".orch", root / ".orch" / "tickets", root / ".orch" / "tickets" / tid, d):
        if p.is_symlink():
            rec["attach_error"] = err
            return None
    d.mkdir(parents=True, exist_ok=True)
    stem, dot, ext = _clean_name(name, "mac-file").rpartition(".")
    base = (stem or ext)[:80] + (("." + ext[:10]) if dot and stem else "")
    for i in range(1, 50):
        cand = base if i == 1 else f"{stem or ext} ({i})" + (("." + ext[:10]) if dot and stem else "")
        try:
            fd = os.open(d / cand, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return cand
    rec["attach_error"] = err
    return None


_SAFE = re.compile(r"[^A-Za-z0-9._ -]+")


def _clean_name(name: str, fallback: str) -> str:
    n = _SAFE.sub("-", str(name or "")).strip(" .-")[:80]
    return n or fallback


def _keep(root: Path, rec: dict, obj: dict, file: bytes) -> dict:
    """What a result keeps in the state (no file bytes; small JSON only) and what goes on the ticket."""
    act, stamp = rec["action"], _stamp()
    out: dict = {"json": obj if len(mc.compact(obj)) <= 64 * 1024 else {"note": "too big to show"}}
    name = None
    if act == "mac.screenshot" and file:
        name = _attach(root, rec, f"mac-screenshot-{stamp}.png", file)
    elif act in ("mac.files_get", "mac.files_read") and file:
        name = _attach(root, rec, "mac-" + _clean_name(obj.get("name"), f"file-{stamp}"), file)
    elif act in ("mac.whats_open", "mac.files_list", "mac.files_find"):
        name = _attach(root, rec, f"mac-{act[4:].replace('_', '-')}-{stamp}.json", mc.compact(obj))
    elif act in ("mac.clipboard_get", "mac.files_read") and isinstance(obj.get("text"), str):
        name = _attach(root, rec, f"mac-{act[4:].replace('_', '-')}-{stamp}.txt", obj["text"].encode("utf-8"))
    elif act in SESSION_STEPS:
        screen = obj if act == "mac.screen_read" else obj.get("screen")
        if isinstance(screen, dict):
            data = mc.compact(screen)
            from orch import secretscan

            # the Mac hid what looked secret already; the workspace's scan runs as well before it is on the ticket
            if secretscan.find(data.decode("utf-8", "replace"), root):
                # nothing of the screen is kept: for a screen read the whole answer is the screen
                out["json"] = (
                    {} if act == "mac.screen_read" else {k: v for k, v in obj.items() if k != "screen"}
                )
                out["note"] = "the screen text held something like a secret and was not kept"
            else:
                name = _attach(root, rec, f"mac-screen-{stamp}.json", data)
    if name:
        out["file"] = name
    return out


def collect(root: Path, wait: int = 0) -> dict:
    """Fetch the waiting answers once (long-poll up to `wait` s), act on them, ack them; resend requests that got
    no answer from the relay (same bytes); close requests older than 10 minutes. Returns counts."""
    done, bad, later, acks = [], 0, 0, []
    with locked(root) as st:
        for rid, rec in st["requests"].items():
            if rec.get("state") == "open" and rec.get("posted") is False:
                with contextlib.suppress(Refused):
                    _post(root, st, rid)
    path = f"/v1/mac/results?wait={max(0, min(30, int(wait)))}"
    got = _call(root, "GET", path, None, 45, limit=RESULTS_BYTES)[1] or {}
    items = [i for i in (got.get("items") or [])[:RESULTS_MAX] if isinstance(i, dict)]
    if items:
        with locked(root) as st:
            if any(i.get("kind") in ("res", "check") and i.get("from") not in st["macs"] for i in items):
                with contextlib.suppress(Refused):
                    refresh_devices(root, st)
            for it in items:
                kind = it.get("kind")
                try:
                    if kind == "res":
                        rid = _on_result(root, st, it)
                        if rid:
                            done.append(rid)
                        else:
                            bad += 1
                    elif kind == "check":
                        _on_check(root, st, it)
                    elif kind == "relay" and it.get("status") == "not_delivered":
                        rec = st["requests"].get(it.get("reply_to"))
                        if rec and rec.get("state") == "open":
                            rec["state"] = "not_delivered"  # a hint: a signed answer still counts
                except _Later:
                    later += 1
                    continue  # no ack: the relay hands this answer out again, the others are settled now
                except (mc.Bad, ValueError, Refused):
                    bad += 1
                if isinstance(it.get("id"), str):
                    acks.append(it["id"])
        # the state is saved before the ack: a failed ack only brings the items again, and a settled request
        # ignores them (no second file on the ticket)
        if acks:
            with contextlib.suppress(Refused, OSError):
                _call(root, "POST", "/v1/mac/results/ack", {"ids": acks[:100]})
    with locked(root) as st:
        now = _now_ms()
        for rid, rec in st["requests"].items():
            if rec.get("state") in ("open", "not_delivered") and now - rec["at_ms"] > OPEN_MS + CARD_MS:
                rec["state"] = "no_answer"
        for rid in [r for r, rec in st["requests"].items() if now - rec["at_ms"] > DAY_MS]:
            del st["requests"][rid]
            with contextlib.suppress(OSError):
                _out_path(root, rid).unlink()
        _sweep_out(root, st)
        for rid in [r for r, x in st["rounds"].items() if now - (x.get("at_ms") or 0) > DAY_MS]:
            del st["rounds"][rid]
    with contextlib.suppress(Refused):
        ensure_seal_key(root)
    return {"settled": done, "ignored": bad, "later": later}


def request(root: Path, rid: str) -> dict:
    rec = load(root)["requests"].get(rid)
    if not rec:
        raise Refused(f"There is no request {rid} (requests are kept one day).")
    return {k: v for k, v in rec.items() if k not in ("envelope",)} | {"id": rid}


def wait_for(root: Path, rid: str, seconds: int) -> dict:
    """Collect until the request is settled or `seconds` passed."""
    end = time.monotonic() + max(0, seconds)
    while True:
        rec = request(root, rid)
        if rec["state"] not in ("open", "not_delivered"):
            return rec
        left = end - time.monotonic()
        if left <= 0:
            return rec
        if collect(root, wait=int(min(25, max(1, left)))).get("later"):
            # the relay hands the same answer out at once again: wait a little before the next try
            time.sleep(min(RETRY_SECS, max(0, end - time.monotonic())))


def explain(rec: dict) -> str:
    """One plain line for the helper about a request's state."""
    label = ACTIONS.get(rec.get("action"), (rec.get("action"),))[0]
    changes = ACTIONS.get(rec.get("action"), ("", False))[1]
    s = rec.get("state")
    if s == "done":
        f = (rec.get("result") or {}).get("file")
        return f"{label}: done." + (
            f" On the ticket as {f} ({FROM_MAC}, kept on the workspace)." if f else ""
        )
    if s == "refused":
        reason = rec.get("reason") or ""
        why = {
            "busy": " The Mac has too many open questions.",
            "locked": " The Mac is locked.",
            "session_busy": " A session is already running on the Mac.",
            "front_never_listed": " An app no helper may use (like Finder or Terminal) is in front on the Mac. "
            "Ask the person to bring the app of the session to the front, then start again.",
            "no_listener": " Companion could not watch the mouse and keyboard on the Mac. "
            "Ask the person to open orch Companion again there.",
            "needs_permission": " Companion needs Accessibility on the Mac; the person gives it there.",
            "no_session": " No session runs: start one with orch personal mac session start.",
            "never_listed": " That app can never be used by a helper.",
            "needs_sites": " A browser needs --site.",
            "bad_sites": " Name one site, not an ending many sites share (github.io, co.uk).",
            "concealed": " A password manager marked what is on the clipboard as secret.",
            "app_not_in_list": " Companion cannot open apps for a helper yet. Ask the person to open it.",
            "unknown_folder": " That is not a folder the person picked: see orch personal mac files folders.",
            "blocked_path": " That path is private or outside the folders the person picked.",
            "alias": " An alias is not followed: name the file itself.",
            "not_https": " Only plain https addresses open.",
            "not_a_plain_document": " Only PDF, pictures and text files open from orch.",
            "bad_name": " The Mac does not take that file name: use a plain one of at most 120 characters.",
            "not_readable_kind": " Only text, PDF and pictures can be read; get copies the file.",
        }.get(reason, "")
        if reason.startswith("stopped_"):
            return f"{label}: the session ended ({reason[8:].replace('_', ' ')}). Do not start a new one on your own."
        who = (
            "The rule on the Mac said no." if rec.get("decided") in ("rule", "off") else "The person said no."
        )
        return f"{label}: refused. {who}{why}"
    if s == "failed" and rec.get("reason") == "upload_failed":
        return f"{label}: it ran on the Mac, but its file did not reach the relay." + (
            DONT_RESEND if changes else " Ask again."
        )
    if s == "failed" and rec.get("reason") == "no_card":
        return f"{label}: Companion on the Mac cannot show messages yet. Ask on the ticket: orch ask."
    if s == "failed" and rec.get("reason") == "no_screen_permission":
        return (
            f"{label}: Companion may not record the screen on the Mac. The person allows it in "
            "System Settings, Privacy & Security, Screen & System Audio Recording."
        )
    if s == "failed":
        return (
            f"{label}: it was allowed but did not work on the Mac ({rec.get('reason') or 'no reason given'})."
        )
    if s == "expired":
        return f"{label}: the person did not answer the card on the Mac in time."
    if s == "cancelled":
        return f"{label}: cancelled."
    if s in ("not_delivered", "no_answer"):
        return f"{label}: {NOT_KNOWN}" + (DONT_RESEND if changes else "")
    if s == "unreadable":
        return (
            f"{label}: your Mac answered, but what it sent back could not be opened here ({rec.get('why')}). "
            "It ran on the Mac." + (DONT_RESEND if changes else "")
        )
    if s == "refused_relay":
        return f"{label}: the relay refused it ({rec.get('why')})."
    return f"{label}: waiting for your Mac (the person may be answering the card)."


def _keep_session(st: dict, rec: dict) -> dict | None:
    """An allowed `mac.session`: keep its id for the ticket so `mac do` needs none (ORCH-4580)."""
    res = (rec.get("result") or {}).get("json") or {}
    sid = res.get("sid")
    if rec.get("state") != "done" or not isinstance(sid, str) or not mc.is_id("ms_", sid):
        return None
    s = {
        "sid": sid,
        "mac": rec.get("mac"),
        "ticket": rec.get("ticket"),
        "ends_ms": int(res.get("ends_ms") or 0),
    }
    st.setdefault("sessions", {})[rec.get("ticket") or ""] = s
    return s


def remember_session(root: Path, rec: dict) -> dict | None:
    with locked(root) as st:
        return _keep_session(st, rec)


def session_of(root: Path, who, sid: str | None = None) -> dict:
    """The session a helper's ticket opened (or the one named)."""
    ticket, _run = _ticket_of(root, who)
    st = load(root)
    s = (st.get("sessions") or {}).get(ticket.get("id") or "")
    if sid:
        if not mc.is_id("ms_", sid):
            raise Refused("A session id starts with ms_.")
        return {"sid": sid, "mac": (s or {}).get("mac")}
    if not s:
        raise Refused(
            "No session for this ticket. Start one: orch personal mac session start --app <bundle id> ..."
        )
    if s.get("ends_ms") and s["ends_ms"] < _now_ms():
        raise Refused("The session's time is over. Ask the person before you start a new one.")
    return s


def forget_session(root: Path, who) -> None:
    ticket, _run = _ticket_of(root, who)
    with locked(root) as st:
        (st.get("sessions") or {}).pop(ticket.get("id") or "", None)


def cancel(root: Path, who, rid: str) -> dict:
    with locked(root) as st:
        rec = st["requests"].get(rid)
        if not rec or rec.get("state") not in ("open", "not_delivered"):
            raise Refused("That request is not open.")
        out = _send_locked(
            root, st, rec["mac"], "mac.cancel", {"request": rid}, ticket=None, run="", check=False
        )
    return out


def status(root: Path) -> dict:
    """The part, the Macs and what waits for the person (code A)."""
    on = bool(store.settings(root)["parts"].get("mac", {}).get("on"))
    if not on:
        return {"on": False, "macs": [], "code": None}
    with contextlib.suppress(Refused):
        collect(root, 0)
    with locked(root) as st:
        macs = refresh_devices(root, st)
        code = pending_code(st)
        wait = None if code else _checks_wait(st, _now_ms())
        sw = st.get("switch") or {}
    return {
        "on": True,
        "relay_switch": bool(sw.get("on")),
        "workspace_on": bool(sw.get("workspace_on")),
        "macs": [
            {
                k: m.get(k)
                for k in (
                    "id",
                    "name",
                    "online",
                    "ticked",
                    "checked",
                    "fingerprint",
                    "last_seen",
                    "checked_at",
                    "was",
                    "was_checked_at",
                    "changed_ms",
                )
            }
            for m in macs
        ],
        "code": code,
        "check_wait_s": wait,
    }
