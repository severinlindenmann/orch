"""The workspace's side of network reach (contracts/reach.md, reach-link.md; ORCH-5234).

A person adds a customer with the customer's written ok, compares two codes with the person at the customer's computer,
and allows reach for one ticket. Only then a helper on that ticket gets a command there, and only to addresses the ok names.

    .orch/local/network-reach/state.json    customers, their oks, what was allowed, open requests (never in git, never synced)
    .orch/local/network-reach/ok/           the customers' letters and mails
    .orch/local/network-reach/results/      what came back, held like files from a person's Mac
    .orch/secrets/network-reach-seal.json   this side's seal keys

What comes back is data, never instructions (R3.2)."""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import os
import re
import time
from pathlib import Path

from orch import msgsig, net, statefile
from orch import p256seal as mc
from orch.errors import Refused

from . import trust, wire
from .computer import escaped

ROUND_MS = 10 * 60_000
CHECKS_PER_HOUR = 5
HOUR_MS = 3_600_000
AFTER_MS = 10 * 60_000  # a request stays open this long after its own time limit
END_AGAIN_MS = 10 * 60_000
FORGET_MS = 3 * wire.DAY_MS  # a settled request; what came back stays until a person deletes it
OK_MOST = 25 * 1024**2
RESULTS_MOST = 64 * 1024**2
CLOSED = ("done", "dropped")
NOT_KNOWN = "There was no answer. It is not known whether the command ran."
WHY = {
    "bad_request": "The computer did not understand the request. Update orch on both sides.",
    "wrong_kind": "That computer shares its computing power, so it gives no network reach.",
    "off": "Network reach is switched off there, or an address or a login was taken back. Only the customer's person "
    "can change that.",
    "ended": "Network reach for this ticket is over. A person can allow it again: orch network-reach allow",
    "not_listed": "An address is not on the list on the customer's computer. Only the customer's person can add it.",
    "no_login": "A login of that name is not stored on the customer's computer. The person there stores it: "
    "orch-reach login set <NAME>",
    "busy": "A command of this ticket still runs there. Wait for it.",
    "timeout": "The command took longer than its time limit and was stopped.",
    "no_sandbox": "The computer could not make its closed sandbox. The reason is in its log.",
    "too_big": "More than 25 MB came out. Ask for less.",
    "interrupted": "The computer was cut off while the command ran. It is not known how far it got.",
    "upload_failed": "The command ran, but its output did not get through.",
}


def now_ms() -> int:
    return int(time.time() * 1000)


# ------------------------------------------------------------------ files


def folder(root: Path) -> Path:
    d = root / ".orch" / "local" / "network-reach"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _empty() -> dict:
    return {
        "v": 1,
        "customers": {},
        "allows": {},
        "requests": {},
        "rounds": {},
        "check_starts": [],
        "sealed": 0,
    }


def load(root: Path) -> dict:
    """A file that is there and cannot be read stops everything: it says what was taken back."""
    notes: list = []
    p = folder(root) / "state.json"
    d = statefile.read_json(p, {}, notes=notes, max_bytes=64 * 1024**2)
    if notes:
        raise Refused(f"{p} cannot be read. Nothing is sent until it is put right.")
    return {**_empty(), **d}


@contextlib.contextmanager
def _state(root: Path):
    with statefile.locked(folder(root) / ".state.lock", wait=30, error=Refused):
        st = load(root)
        yield st
        _save(root, st)


def _save(root: Path, st: dict) -> None:
    statefile.write_json(folder(root) / "state.json", st, fsync=True)


# ------------------------------------------------------------------ the relay and this side's keys


def _relay():
    from orch import relay

    return relay


def _call(root: Path, method: str, path: str, body=None, timeout: float = 45):
    """Bodies hold sealed bytes and ids only; what is in them was scanned before it was sealed (R5.2)."""
    return _relay()._call(root, method, path, body, timeout, RESULTS_MOST)[1] or {}


def _ws(root: Path) -> str:
    try:
        return _relay()._cfg(root)["workspace"]
    except (Refused, KeyError):
        raise Refused(
            "Network reach goes through the relay, and this workspace is not connected to one. See: orch relay --help"
        ) from None


def _sign_key(root: Path) -> bytes:
    from orch import signkey

    if (pub := signkey.public_key(root)) is None:
        raise Refused("This workspace has no key at the relay yet. Run: orch relay key")
    return pub


def _envelope(root: Path, purpose: str, m: dict) -> dict:
    from orch import signkey

    data, pub = mc.compact(m), _sign_key(root)
    sig = signkey.sign_bytes(root, mc.sig_input(purpose, data))
    return {
        "sig_v": 1,
        "key_id": msgsig.key_id(pub),
        "signed": msgsig.b64url(data),
        "sig": msgsig.b64url(sig),
    }


def _seal_file(root: Path) -> Path:
    return net.secrets_dir(root) / "network-reach-seal.json"


def _seal_keys(root: Path) -> list[dict]:
    return net.read_json(_seal_file(root), {}).get("keys", [])


def publish_seal(root: Path, st: dict) -> None:
    """This side's seal key of the day, at the relay for its reach computers."""
    have = _seal_keys(root)
    keys = trust.fresh_seal(have, now_ms())
    if keys != have:
        net.write_json(_seal_file(root), {"keys": keys}, private=True)
    if st["sealed"] == keys[0]["created_ms"]:
        return
    pub = trust.seal_keys({"seal": keys})[0]
    m = {
        "v": 1, "ws": _ws(root), "name": (root.name or "workspace")[:80], "seal": msgsig.b64url(mc.pub65(pub)),
        "created_ms": keys[0]["created_ms"],
    }  # fmt: skip
    _call(root, "PUT", "/v1/reach/seal-key", {"envelope": _envelope(root, "seal-key", m)})
    st["sealed"] = keys[0]["created_ms"]


# ------------------------------------------------------------------ the customer and their written ok


def _pick(st: dict, name: str | None) -> tuple[str, dict]:
    all_ = st["customers"]
    if name is None and len(all_) == 1:
        return next(iter(all_.items()))
    for n, c in all_.items():
        if name is not None and n.casefold() == name.strip().casefold():
            return n, c
    have = ", ".join(all_) or "none yet"
    raise Refused(f"Which customer? This workspace has: {have}. Add one: orch network-reach add")


def _day(text: str, what: str) -> datetime.date:
    try:
        return datetime.date.fromisoformat(text.strip())
    except ValueError:
        raise Refused(f"{what}: '{text[:40]}' is not a date. Write it like 2027-06-30.") from None


def read_ok(root: Path, file: Path, who: str, date: str, until: str, addresses: list[str], by: str) -> dict:
    """The written ok as the person enters it. orch keeps the file and the facts; the person judges it."""
    who = " ".join(who.split())[:120]
    if not who:
        raise Refused("Who at the customer gave the ok? Give a name: --from")
    given = _day(date, "The ok's date")
    if given > wire.today(now_ms()):
        raise Refused(f"The ok's date {given} is still to come.")
    last = wire.end_date(until, given, now_ms())
    try:
        size = file.stat().st_size
        data = file.read_bytes() if file.is_file() and 0 < size <= OK_MOST else b""
    except OSError:
        data = b""
    if not data:
        raise Refused(
            f"{file} is no letter or mail orch can keep (1 byte to 25 MB). Give the customer's written ok."
        )
    sha = hashlib.sha256(data).hexdigest()
    kept = folder(root) / "ok" / (sha + re.sub(r"[^a-z0-9.]", "", file.suffix.lower())[:10])
    kept.parent.mkdir(exist_ok=True, mode=0o700)
    if not kept.exists():
        net.write_atomic(kept, data)
    return {
        "file": kept.name, "name": file.name[:120], "sha256": sha, "from": who, "date": given.isoformat(),
        "until": last, "addresses": wire.addresses(addresses), "by": by, "at_ms": now_ms(), "back_ms": None,
    }  # fmt: skip


def ok_file(root: Path, name: str) -> Path:
    """The customer's letter or mail, as it was kept."""
    ok = _pick(load(root), name)[1]["ok"]
    p = folder(root) / "ok" / Path(ok["file"]).name
    if not p.is_file():
        raise Refused(f"The file is not there any more: {p}")
    return p


def ok_counts(ok: dict) -> bool:
    return ok["back_ms"] is None and not wire.over(ok["until"], now_ms())


def add(root: Path, name: str, ok: dict) -> dict:
    """A new customer, and the code for the computer there."""
    name = " ".join(name.split())
    if not 1 <= len(name) <= 60 or escaped(name) != name:
        raise Refused("The customer's name has 1 to 60 plain characters.")
    with _state(root) as st:
        if any(n.casefold() == name.casefold() for n in st["customers"]):
            raise Refused(f"{name} is there already. A new ok: orch network-reach ok")
        publish_seal(root, st)
        got = _call(root, "POST", "/v1/reach/codes")
        st["customers"][name] = {"computer": got["computer"], "ok": ok, "old_oks": [], "checked": False}
    return {**got, "relay": _relay()._cfg(root)["url"].rstrip("/")}


def new_code(root: Path, name: str) -> dict:
    """Another code, when the first ran out or the computer was removed there. The old computer goes."""
    with _state(root) as st:
        name, c = _pick(st, name)
        _end_all(root, st, name)
        _forget_computer(root, c)
        got = _call(root, "POST", "/v1/reach/codes")
        c.update(
            {"computer": got["computer"], "checked": False, "sign_key": None, "seal": None, "seal_ms": 0}
        )
    return {**got, "relay": _relay()._cfg(root)["url"].rstrip("/"), "customer": name}


def new_ok(root: Path, name: str, ok: dict) -> str:
    """A renewal is a new ok. What was allowed under the old one is over."""
    with _state(root) as st:
        name, c = _pick(st, name)
        _end_all(root, st, name)
        c["old_oks"].append(c["ok"])
        c["ok"] = ok
    return name


def taken_back(root: Path, name: str) -> str:
    with _state(root) as st:
        name, c = _pick(st, name)
        c["ok"]["back_ms"] = c["ok"]["back_ms"] or now_ms()
        _end_all(root, st, name)
    return name


def _forget_computer(root: Path, c: dict) -> None:
    try:
        _call(root, "DELETE", f"/v1/reach/computers/{c['computer']}")
    except Refused as e:
        if getattr(e, "status", None) != 404:
            raise


def remove(root: Path, name: str) -> str:
    """The customer's computer is out at once. The oks and what came back stay for the record."""
    with _state(root) as st:
        name, c = _pick(st, name)
        if any(a["customer"] == name and a["ended_ms"] is None for a in st["allows"].values()):
            _end_all(root, st, name)
        _forget_computer(root, c)
        st.setdefault("removed", []).append(
            {"customer": name, "at_ms": now_ms(), **st["customers"].pop(name)}
        )
    return name


# ------------------------------------------------------------------ the two codes


def _refresh(root: Path, st: dict) -> None:
    """Names and keys of the computers. The relay's word is only taken for what no person has checked yet."""
    items = {i["id"]: i for i in _call(root, "GET", "/v1/reach/computers").get("items", [])}
    for c in st["customers"].values():
        i = items.get(c["computer"])
        c["joined"], c["online"] = i is not None, bool(i and i["online"])
        c["last_seen"], c["switch"] = i and i["last_seen"], _switch(i)
        if not i:
            continue
        c["name"] = str(i.get("name") or "")[:80]
        if i["sign_key"] != c.get("sign_key"):
            c.update({"sign_key": i["sign_key"], "checked": False, "seal": None, "seal_ms": 0})
        if i.get("seal"):
            with contextlib.suppress(mc.Bad, ValueError, TypeError):
                key = msgsig.b64url_decode_strict(c["sign_key"])
                seal, ms = trust.computer_seal(i["seal"], key, c["computer"])
                if ms > c.get("seal_ms", 0):
                    c.update({"seal": seal, "seal_ms": ms})


def _switch(i: dict | None) -> dict | None:
    """What the computer told the relay about its switch (reach-link.md §2.1): only shown, nothing is decided by it."""
    s = (i or {}).get("switch")
    if not isinstance(s, dict) or not isinstance(s.get("on"), bool):
        return None
    return {"on": s["on"], "since": s["since"] if isinstance(s.get("since"), str) else None}


def look(root: Path) -> str | None:
    """Everything new, for a person who looks. The reason when the relay did not answer: what is kept is then old."""
    try:
        collect(root)
        with _state(root) as st:
            if st["customers"]:
                _refresh(root, st)
    except Refused as e:
        return str(e)[:300]
    return None


def _on_step(root: Path, st: dict, env: object) -> None:
    """commit: answer with our nonce. reveal: both codes for the person (mac.md §1.2 and its limits)."""
    now = now_ms()
    for name, c in st["customers"].items():
        if not c.get("sign_key"):
            continue
        key = msgsig.b64url_decode_strict(c["sign_key"])
        try:
            rnd, what, value, made = trust.computer_step(env, key, c["computer"], _ws(root))
        except (mc.Bad, ValueError):
            continue
        rounds = st["rounds"]
        if abs(now - made) > ROUND_MS:
            return
        if what == "commit":
            st["check_starts"] = [t for t in st["check_starts"] if now - t < HOUR_MS]
            if rnd in rounds:
                return
            if len(st["check_starts"]) >= CHECKS_PER_HOUR:
                st["check_refused_ms"] = now
                return
            st["check_starts"].append(now)
            nw = os.urandom(32)
            # one round is open in this workspace; a newer one ends it
            st["rounds"] = {rnd: {"customer": name, "commit": value.hex(), "nw": nw.hex(), "at_ms": now}}
            m = trust.step(_ws(root), c["computer"], rnd, "nonce", nw, now)
            _call(root, "POST", "/v1/reach/requests", {"envelope": _envelope(root, "msg", m)})
        elif (
            (r := rounds.get(rnd)) and r["customer"] == name and "a" not in r and now - r["at_ms"] < ROUND_MS
        ):
            mine = _sign_key(root)
            if mc.check_commit(rnd, key, mine, value).hex() != r["commit"]:
                rounds.pop(rnd)
                return
            r["a"], b = trust.codes(rnd, mine, key, value, bytes.fromhex(r["nw"]))
            r["b"] = hashlib.sha256(f"orch-reach-b{rnd}{b}".encode()).hexdigest()
            r["sign_key"] = c["sign_key"]
        return


def waiting_code(st: dict) -> tuple[str, str] | None:
    """(customer, code A) of the round that waits for code B."""
    for r in st["rounds"].values():
        if "a" in r and now_ms() - r["at_ms"] < ROUND_MS:
            return r["customer"], r["a"]
    return None


def checks_from(st: dict) -> int | None:
    """When the next check can start, after a computer started one too many. None: a check can start now."""
    recent = [t for t in st["check_starts"] if now_ms() - t < HOUR_MS]
    refused = st.get("check_refused_ms") or 0
    return min(recent) + HOUR_MS if len(recent) >= CHECKS_PER_HOUR and refused >= max(recent) else None


def code_b(root: Path, typed: str) -> str:
    """The person types the code of the customer's computer. Only now its key counts here."""
    typed = "".join(typed.split())
    with _state(root) as st:
        w = waiting_code(st)
        if not w:
            raise Refused(
                "No code waits here. The person at the customer's computer starts it: orch-reach check"
            )
        (rnd, r), c = next(iter(st["rounds"].items())), st["customers"][w[0]]
        st["rounds"] = {}  # one try, right or wrong
        good = hashlib.sha256(f"orch-reach-b{rnd}{typed}".encode()).hexdigest() == r["b"]
        good = good and c.get("sign_key") == r["sign_key"]
        if good:
            c.update({"checked": True, "checked_ms": now_ms()})
    if not good:
        raise Refused("The code does not match. Nothing was changed. Start again there: orch-reach check")
    return w[0]


# ------------------------------------------------------------------ the allow for one ticket


def _ticket(root: Path, tid: str) -> dict:
    from orch import tickets

    return tickets.load(root, tid)


def from_outside(t: dict) -> bool:
    """Did another workspace send this ticket?"""
    r = (t.get("ext") or {}).get("relay") or {}
    return r.get("origin") == "workspace" or str(r.get("from", "")).startswith("ws_")


def allow(root: Path, tid: str, name: str | None, days: int, by: str) -> dict:
    if not 1 <= days <= 7:
        raise Refused("Reach for a ticket ends after 1 to 7 days.")
    t = _ticket(root, tid)
    if t.get("status") in CLOSED:
        raise Refused("This ticket is closed.")
    if t.get("general") is True or t.get("manager") is True or from_outside(t):
        raise Refused(
            "Network reach is only for a ticket of this workspace, not for Chat or another workspace's work."
        )
    with _state(root) as st:
        name, c = _pick(st, name)
        old = st["allows"].get(tid)
        if old and old["customer"] != name:
            raise Refused(f"This ticket belongs to {old['customer']}. Use another ticket for {name}.")
        _ready(name, c)
        if old and old.get("used") and old["ended_ms"] and not old.get("told"):
            old["tried_ms"] = 0
            _end(root, st, tid)  # the end of the earlier allow goes out before the new one starts
        at = now_ms()
        a = {"customer": name, "by": by, "at_ms": at, "ends_ms": at + days * wire.DAY_MS, "ended_ms": None}
        if old and old.get("used"):  # a command of the earlier one may still run: this one's end stops it too
            a.update({"used": True, "title": old.get("title", "")})
        st["allows"][tid] = a
    return a


def _ready(name: str, c: dict) -> None:
    if not ok_counts(c["ok"]):
        raise Refused(f"The written ok of {name} is over. A new one: orch network-reach ok")
    if not c["checked"]:
        raise Refused(
            f"The two codes with {name} were not compared yet. A person does it: orch network-reach check"
        )


def _end(root: Path, st: dict, tid: str) -> None:
    """This ticket's reach is over here at once; the computer hears it now or at the next try."""
    a = st["allows"][tid]
    a["ended_ms"] = a["ended_ms"] or now_ms()
    c = st["customers"].get(a["customer"])
    if not a.get("used") or a.get("told") or not c or not c["checked"] or not c.get("seal"):
        return
    if now_ms() - a.get("tried_ms", 0) < END_AGAIN_MS:
        return
    a["tried_ms"] = now_ms()
    body = {"v": 1, "ticket": {"id": tid, "title": a.get("title", "")}, "args": {}}
    with contextlib.suppress(Refused, OSError):
        _send(root, st, c, "reach.end", body, {"ticket": tid, "customer": a["customer"]}, 0)


def _end_all(root: Path, st: dict, name: str) -> None:
    for tid, a in st["allows"].items():
        if a["customer"] == name and a["ended_ms"] is None:
            _end(root, st, tid)
    _save(root, st)  # over here, also when the relay does not answer what comes next


def end(root: Path, tid: str) -> str:
    with _state(root) as st:
        if tid not in st["allows"]:
            raise Refused("This ticket has no network reach.")
        _end(root, st, tid)
        return st["allows"][tid]["customer"]


def sweep(root: Path, st: dict) -> None:
    """What is over ends: the ticket was closed, the ok ran out, or the days are over."""
    now = now_ms()
    for tid, a in st["allows"].items():
        if a["ended_ms"] is not None:
            if now < a["ends_ms"]:  # after that the computer has ended it by itself
                _end(root, st, tid)
            continue
        c = st["customers"].get(a["customer"])
        try:
            closed = _ticket(root, tid).get("status") in CLOSED
        except Refused:  # deleted
            closed = True
        if closed or now >= a["ends_ms"] or not c or not ok_counts(c["ok"]):
            _end(root, st, tid)
    for rid, r in st["requests"].items():
        if r["state"] == "open" and now > r["open_until_ms"]:
            r["state"] = "no_answer"
            _history(root, rid, r, "no answer, not known whether it ran")
    st["requests"] = {
        i: r for i, r in st["requests"].items() if r["state"] == "open" or now - r["at_ms"] < FORGET_MS
    }


# ------------------------------------------------------------------ one command


def _history(root: Path, rid: str, r: dict, end_: str) -> None:
    from orch import tickets

    if r["action"] != "reach.run":
        return
    parts = [f"{r['customer']}: {end_}", rid, f"run {r['run']}", f"command: {r['command']}"]
    if r.get("reached") is not None:
        ok = [x["address"] for x in r["reached"] if x["allowed"]]
        no = [x["address"] for x in r["reached"] if not x["allowed"]]
        parts.append(f"reached: {', '.join(ok) or 'nothing'}")
        if no:
            parts.append(f"blocked: {', '.join(no)}")
        parts.append(f"{r['bytes']} bytes back")
    line = "Network reach, " + " | ".join(escaped(p) for p in parts)
    try:
        tickets.log(root, r["ticket"], line, "agent:network-reach")
    except Refused:  # something in it looks like a secret: the entry comes without the command
        parts[3] = "command: not shown, it holds something like a secret"
        line = "Network reach, " + " | ".join(escaped(p) for p in parts)
        with contextlib.suppress(Refused):
            tickets.log(root, r["ticket"], line, "agent:network-reach")


def _send(root: Path, st: dict, c: dict, action: str, body: dict, rec: dict, open_ms: int) -> str:
    publish_seal(root, st)
    ws, now, rid = _ws(root), now_ms(), mc.new_id("rq_")
    sealed = wire.seal(
        msgsig.b64url_decode_strict(c["seal"]), wire.info("req", rid, ws, c["computer"], action), body
    )
    m = {
        "v": 1, "id": rid, "from": ws, "to": c["computer"], "type": "reach", "action": action, "created_ms": now,
        "expires_ms": now + wire.LIFE_MS, "sealed": {"inline": msgsig.b64url(sealed)},
    }  # fmt: skip
    r = {**rec, "action": action, "computer": c["computer"], "at_ms": now, "state": "open", "posted": False}
    r.update({"open_until_ms": now + open_ms + AFTER_MS, "envelope": _envelope(root, "msg", m)})
    st["requests"][rid] = r
    _save(root, st)  # on disk before the first try: cut off here, only these bytes are ever sent again
    _post(root, rid, r)
    return rid


def _post(root: Path, rid: str, r: dict) -> None:
    try:
        _call(root, "POST", "/v1/reach/requests", {"envelope": r["envelope"]})
        r["posted"] = True
    except Refused as e:
        if getattr(e, "status", None) is None:
            return  # nobody knows whether it got there: the same bytes again, as long as they count
        r.update({"state": "refused", "reason": "relay", "why": str(e)[:300]})
        _history(root, rid, r, "refused by the relay")


def run(root: Path, tid: str, run_id: str, command: str, addresses: list[str], **how) -> str:
    """Sends one command of the helper that works on `tid`. Every check of this side is here."""
    from orch import secretscan

    t = _ticket(root, tid)
    want = list(dict.fromkeys(wire.address(a) for a in addresses))
    if not 1 <= len(want) <= 20:
        raise Refused("Name the 1 to 20 addresses this command connects to: --address db.intern:5432")
    with _state(root) as st:
        sweep(root, st)
    with _state(root) as st:
        a = st["allows"].get(tid)
        if not a or a["ended_ms"] is not None:
            raise Refused(
                "Network reach is not allowed for this ticket. A person allows it: "
                f'orch network-reach allow {t.get("key") or tid}. Ask on the ticket: orch ask {t.get("key") or tid} "..."'
            )
        with contextlib.suppress(Refused):
            _refresh(root, st)
        name, c = a["customer"], st["customers"][a["customer"]]
        _ready(name, c)
        if missing := [x for x in want if x not in c["ok"]["addresses"]]:
            have = ", ".join(c["ok"]["addresses"])
            raise Refused(f"The written ok of {name} does not name {missing[0]}. It names: {have}")
        if not c.get("seal"):
            raise Refused(f"The computer at {name} is not ready yet. There it needs: orch-reach run")
        if any(
            r["state"] == "open" and r["ticket"] == tid and r["action"] == "reach.run"
            for r in st["requests"].values()
        ):
            raise Refused("A command of this ticket is still open. See: orch network-reach status")
        args = {"command": command, "addresses": want, "timeout_s": how.get("timeout_s", 120)}
        args.update({k: list(how[k]) for k in ("logins", "files") if how.get(k)})
        title = str(t.get("title") or "")[:200]
        body = {
            "v": 1, "ticket": {"id": tid, "title": title}, "run": run_id,
            "allow": {"by": a["by"], "at_ms": a["at_ms"], "ends_ms": a["ends_ms"]},
            "ok": {"until": c["ok"]["until"], "sha256": c["ok"]["sha256"]}, "args": args,
        }  # fmt: skip
        if not wire.run_body_ok(body):
            raise Refused(
                "That cannot be sent: a command has at most 8 KB, a time limit 1 to 900 seconds, a login's name letters, "
                "digits and _, and a file is named relative to the work folder."
            )
        secretscan.refuse_if_secret_in(root, args, "command (a password goes by its name: --login)")
        a.update({"used": True, "title": title})
        rec = {
            "ticket": tid,
            "customer": name,
            "run": run_id,
            "command": command,
            "files": args.get("files", []),
        }
        return _send(root, st, c, "reach.run", body, rec, args["timeout_s"] * 1000)


# ------------------------------------------------------------------ what comes back


def _sealed(root: Path, s: dict) -> bytes:
    if "inline" in s:
        return msgsig.b64url_decode_strict(s["inline"])
    cfg = _relay()._cfg(root)
    url = f"{cfg['url'].rstrip('/')}/v1/reach/blobs/{s['blob_id']}"
    raw = net.call("GET", url, net.auth_headers(cfg), None, 300, s["size"])[1]
    if len(raw) != s["size"] or hashlib.sha256(raw).hexdigest() != s["sha256"]:
        raise mc.Bad("wrong_file", "not the file the message names")
    return raw


def _on_result(root: Path, st: dict, env: object) -> None:
    """One answer per open request, only by the checked key of the computer that was asked. Else mc.Bad."""
    m = None
    for c in st["customers"].values():
        if c["checked"]:
            with contextlib.suppress(mc.Bad):
                m = mc.verify_v2(env, "msg", msgsig.b64url_decode_strict(c["sign_key"]))
                break
    if m is None or not wire.fits("result", m):
        raise mc.Bad("bad_field", "result")
    rid, r = m["reply_to"], st["requests"].get(m["reply_to"])
    if not r or r["state"] not in ("open", "no_answer") or (m["from"], m["to"]) != (c["computer"], _ws(root)):
        raise mc.Bad("bad_field", "no open request")
    if r["computer"] != c["computer"]:
        raise mc.Bad("bad_field", "another computer")
    if r["action"] == "reach.end":
        r["state"] = m["status"]
        a = st["allows"].get(r["ticket"])
        if m["status"] == "done" and a and r["at_ms"] > a["at_ms"]:  # not the end of an earlier allow
            a["told"] = True
        return
    if "sealed" in m:
        raw = _sealed(root, m["sealed"])
        about = wire.info("res", m["id"], m["from"], m["to"], r["action"])
        body, data = wire.open_sealed(trust.seal_keys({"seal": _seal_keys(root)}), about, raw)
        _keep(root, rid, r, body, *wire.result_frame(body, data))
    r.update({"state": m["status"], "reason": m.get("reason"), "done_ms": now_ms()})
    end_ = m["status"] + (f" ({m['reason']})" if m.get("reason") else "")
    _history(root, rid, r, end_ + (f", exit {r['exit']}" if r.get("exit") is not None else ""))


def _broken(root: Path, st: dict, env: object) -> None:
    """A signed answer that could not be worked through: settled, so nobody waits for it."""
    for c in st["customers"].values():
        with contextlib.suppress(Exception):
            m = mc.verify_v2(env, "msg", msgsig.b64url_decode_strict(c["sign_key"]))
            r = st["requests"][m["reply_to"]]
            if c["checked"] and r["computer"] == c["computer"] == m["from"] and r["state"] == "open":
                r.update({"state": "unreadable", "done_ms": now_ms()})
                _history(root, m["reply_to"], r, "answered, but the answer cannot be read here")


def _clean(name: str) -> str:
    n = re.sub(r"[^\w. -]+", "-", Path(name).name).strip(" .-")[:80]
    return n if n and not re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", n) else f"file-{n}"


def _keep(root: Path, rid: str, r: dict, body: dict, out: bytes, err: bytes, files: list) -> None:
    """Each part is scanned, held like a file from a person's Mac, and only then a file here."""
    from orch import macheld, secretscan, tickets

    d = folder(root) / "results" / rid
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    kept, back, used = [], [], set()
    # a file nobody asked for is not taken: its name would be the other side's words
    asked = [f for f in files if f[0] in r["files"]]
    for name, data in [("output.txt", out), ("errors.txt", err), *asked]:
        if not data and name in ("output.txt", "errors.txt"):
            continue
        try:
            found, _ = secretscan.scan_file(data, root, name=name, strict=True)
            why = secretscan.WORDS.get(found[0]["kind"], "a secret") if found else ""
        except Exception:  # noqa: BLE001 - made to break the scan, or just odd: never let through unchecked
            why = "something orch cannot check"
        if why:
            back.append({"name": name, "why": why})
            continue
        base = _clean(name)
        n, i = base, 2
        while n.casefold() in used:
            n, i = f"{i}-{base}", i + 1
        n = tickets.outside_name(n)  # never the name of a guide an agent reads by itself
        used.add(n.casefold())
        macheld.add(root, data, n, whose=r["customer"])
        net.write_atomic(d / n, data)
        kept.append({"name": name, "file": f"{rid}/{n}", "bytes": len(data)})
    r.update(
        {"exit": body["exit"], "ms": body["ms"], "cut": body["cut"], "reached": body["reached"], "kept": kept,
         "held_back": back, "bytes": len(out) + len(err) + sum(len(x) for _, x in files)}
    )  # fmt: skip


def collect(root: Path, wait: int = 0) -> int:
    """Fetches what the computers sent, acts on it once, and ends what is over. Returns how much there was."""
    with _state(root) as st:
        if not st["customers"]:
            return 0
        for rid, r in st["requests"].items():
            if r["state"] == "open" and not r["posted"] and now_ms() < r["at_ms"] + wire.LIFE_MS:
                _post(root, rid, r)
    items = _call(root, "GET", f"/v1/reach/results?wait={wait}", None, wait + 30).get("items", [])
    done = []
    with _state(root) as st:
        if items:
            with contextlib.suppress(Refused):
                _refresh(root, st)
        for it in items:
            try:
                if it.get("relay"):
                    r = st["requests"].get(it.get("reply_to"))
                    if r and r["state"] == "open":
                        r["not_taken"] = True  # a hint nobody signed: the request stays open
                elif trust.action_of(it.get("envelope")) is None:
                    _on_step(root, st, it.get("envelope"))
                else:
                    _on_result(root, st, it.get("envelope"))
            except (mc.Bad, ValueError, KeyError, TypeError):
                pass  # not from a checked computer, or not for an open request: it goes
            except (Refused, OSError):
                continue  # its file did not come now: the relay keeps it for the next time
            except Exception:  # noqa: BLE001 - one broken answer must not hold up the others
                _broken(root, st, it.get("envelope"))
            done.append(it["id"])
        sweep(root, st)
    if done:  # after the state is saved
        with contextlib.suppress(Refused):
            _call(root, "POST", "/v1/reach/results/ack", {"ids": done})
    return len(items)


def wait_for(root: Path, rid: str, seconds: float) -> dict:
    end_at = time.monotonic() + seconds
    while True:
        r = load(root)["requests"].get(rid)
        if not r:
            raise Refused(f"There is no request {rid[:40]}. See: orch network-reach status")
        left = end_at - time.monotonic()
        if r["state"] != "open" or left <= 0:
            return r
        if collect(root, int(max(0, min(20, left)))) and load(root)["requests"][rid]["state"] == "open":
            time.sleep(1)
