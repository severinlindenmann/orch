"""The computer in the customer's network (contracts/reach.md §5 to §7; ORCH-5233).

It takes requests of the one workspace its person checked, looks at each in the contract's order, runs the
command in the closed sandbox of its ticket and answers once. How a request comes in and an answer goes out is not
its business: `take` gets an envelope, `answers` gives what is to be sent.

    <folder>/settings.json   what the person decides: the switch, the end date, the addresses, more programs
    <folder>/logins.json     the logins the person stored, by name; never in a message
    <folder>/keys.json       this computer's keys and the workspace it belongs to
    <folder>/state.json      requests seen, tickets that ended, answers still to send
    <folder>/log.txt         every request, also a refused one, for the person to read
    <folder>/system          the sandbox's own file system
    <folder>/tickets/        a ticket's work folder, <ticket>.<rev>.tar: of no use once a login changed (`rev`)

Off after install. Nothing a message says changes the first three."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from orch import msgsig, statefile
from orch import p256seal as mc
from orch.errors import Refused

from . import trust, wire

HIDDEN = "[hidden]"
SEEN_MS = wire.DAY_MS
ENDED_MS = 7 * wire.DAY_MS
FUTURE_MS = 5 * 60_000
LOGIN_LEAST = 4  # a shorter value would be hidden in ordinary words
ALONE = ".orch-no-spare"  # in the home folder: orch.spare does not use this computer
LEAVE_S = 15  # `leave` waits this long for a running command to stop
OFF = {"v": 1, "on": False, "until": None, "addresses": [], "programs": []}
_LOGIN = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")


class Link(Protocol):
    """The way to the relay for sealed files too big for a message. Both raise OSError or Refused when it fails."""

    def fetch(self, blob_id: str, size: int) -> bytes: ...
    def upload(self, data: bytes) -> str: ...


def home() -> Path:
    return Path(os.environ.get("ORCH_REACH_HOME") or Path.home() / ".local" / "share" / "orch-reach")


def now_ms() -> int:
    return int(time.time() * 1000)


def machine() -> Path:
    """Where the marks for the whole machine are: every account can see a name there, also of a private home."""
    return Path(os.environ.get("ORCH_MACHINE_DIR") or "/var/tmp")


def _mark() -> Path:
    """This account gives network reach: orch.spare takes no session on the machine while it is there."""
    return machine() / f"orch-no-spare.{getattr(os, 'getuid', lambda: 0)()}"


def _make_mark() -> None:
    """A folder of this account, never a link or a name somebody else made. Its time is renewed: systems clear out
    what nobody touched for weeks."""
    p = _mark()
    with contextlib.suppress(FileExistsError):
        p.mkdir()
    if not _is_mark(p):
        raise FileExistsError(17, "something else has that name")
    os.utime(p)


def _is_mark(p: Path) -> bool:
    """Nobody can make a mark in another account's name: the folder belongs to the account it names."""
    s = p.lstat()
    return stat.S_ISDIR(s.st_mode) and p.name.rpartition(".")[2] == str(s.st_uid)


def shares_power(homes: list[Path] | None = None) -> Path | None:
    """What shows this machine works as a spare computer: its folder in a home orch can look into, or the mark a
    session of any account leaves for the whole machine."""
    if homes is None:
        homes = [Path.home()]
        for top in ("/home", "/Users"):
            with contextlib.suppress(OSError):
                homes += sorted(Path(top).iterdir())
    for h in homes:
        with contextlib.suppress(OSError):
            if (h / "orch-spare").is_dir():
                return h / "orch-spare"
    with contextlib.suppress(OSError):
        for p in sorted(machine().glob("orch-spare.*")):
            with contextlib.suppress(OSError):
                if _is_mark(p):
                    return p
    return None


def escaped(text: object) -> str:
    """One field of the log: nothing in it can start a line of its own, hide a part of one or end the field."""
    out = []
    for c in str(text):
        o = ord(c)
        if c == "\\":
            out.append("\\\\")
        elif c == "|":  # between two fields of a line
            out.append("\\|")
        elif (
            o < 32
            or 127 <= o < 160
            or o in (0x2028, 0x2029, 0x061C, 0xFEFF)
            or 0x200B <= o <= 0x200F
            or 0x202A <= o <= 0x202E
            or 0x2060 <= o <= 0x206F
            or 0xD800 <= o <= 0xDFFF
        ):
            out.append(f"\\u{o:04x}")
        else:
            out.append(c)
    return "".join(out)


class Computer:
    def __init__(
        self,
        folder: Path,
        *,
        link: Link | None = None,
        engine=None,
        clock: Callable[[], int] = now_ms,
        shared: Callable[[], object] = shares_power,
    ):
        self.folder, self.link, self.clock, self.shared = folder, link, clock, shared
        self._engine = engine
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        folder.chmod(0o700)
        self._lock = threading.RLock()
        self._running: dict[str, str] = {}  # ticket -> request

    # -------------------------------------------------------------- files

    def _read(self, name: str) -> dict:
        """A file that is there and cannot be read stops everything: it may hold a switch that is off."""
        p, notes = self.folder / name, []
        d = statefile.read_json(p, {}, notes=notes, max_bytes=64 * 1024**2)
        if notes:
            raise Refused(f"{p} cannot be read. Nothing runs until it is put right.")
        return d

    def _write(self, name: str, d: dict) -> None:
        statefile.write_json(self.folder / name, d, fsync=True)
        (self.folder / name).chmod(0o600)

    def settings(self) -> dict:
        return {**OFF, **self._read("settings.json")}

    def _change(self, **new) -> None:
        with statefile.locked(self.folder / ".settings.lock", error=Refused):
            self._write("settings.json", {**self.settings(), **new})

    def _logins(self) -> dict:
        """`rev` counts the times a stored login was changed or removed."""
        return {"rev": 0, "values": {}, **self._read("logins.json")}

    def logins(self) -> dict[str, str]:
        return self._logins()["values"]

    @contextlib.contextmanager
    def _state(self):
        with self._lock, statefile.locked(self.folder / ".state.lock", wait=20, error=Refused):
            st = {"v": 1, "seen": {}, "ended": {}, "answers": {}, "tickets": {}, **self._read("state.json")}
            yield st
            if (self.folder / "keys.json").exists():  # after `leave` nothing is written again
                self._write("state.json", st)

    # -------------------------------------------------------------- what the person decides

    def engine(self):
        if self._engine is None:
            if not sys.platform.startswith("linux"):
                raise Refused(self.no_engine())
            from . import box_linux

            self._engine = box_linux
        return self._engine

    @staticmethod
    def no_engine() -> str:
        what = {"darwin": "a Mac", "win32": "Windows"}.get(sys.platform, "this system")
        return (
            f"Network reach does not turn on here: {what} cannot close a command off with a file system of its own and "
            "fixed limits. Use a Linux computer in this network."
        )

    def set_addresses(self, texts: list[str]) -> list[str]:
        new = wire.addresses(texts) if texts else []
        self._change(addresses=new)
        return new

    def set_until(self, text: str) -> str:
        now = self.clock()
        d = wire.end_date(text, wire.today(now), now)
        self._change(until=d)
        return d

    def set_login(self, name: str, value: str | None) -> None:
        if not _LOGIN.fullmatch(name):
            raise Refused(f"'{name[:80]}' is not a login's name. Use letters, digits and _, like PGPASSWORD.")
        if value is not None and (len(value) < LOGIN_LEAST or "\0" in value):
            raise Refused(
                f"A login has at least {LOGIN_LEAST} characters, else it cannot be hidden in a result."
            )
        with statefile.locked(self.folder / ".settings.lock", error=Refused):
            d = self._logins()
            if d["values"].get(name) not in (None, value):  # a ticket's work folder may hold the old one
                d["rev"] += 1
            if value is None:
                d["values"].pop(name, None)
            else:
                d["values"][name] = value
            self._write("logins.json", d)
        self.tidy()

    def set_programs(self, names: list[str]) -> list[str]:
        from . import programs

        self.engine()
        have = programs.build(self.folder / "system", names)
        self._change(programs=names)
        return have

    def turn_on(self) -> None:
        s, k = self.settings(), self._read("keys.json")
        self._one_job()
        engine = self.engine()
        if not k.get("workspace"):
            raise Refused("This computer belongs to no workspace yet. Run: orch-reach join <address> <code>")
        if not k["workspace"].get("checked"):
            raise Refused("The two codes were not compared yet. Run: orch-reach check")
        if not s["addresses"]:
            raise Refused("The list of addresses is empty. Add the first one, like db.intern:5432.")
        if not s["until"] or wire.over(s["until"], self.clock()):
            raise Refused("There is no end date, or it is past. Set one, at most 12 months from today.")
        if not (self.folder / "system").is_dir():
            self.set_programs(s["programs"])
        if why := engine.why_not(self.folder / "system"):
            raise Refused(f"Network reach does not turn on here. {why}")
        try:
            _make_mark()
        except OSError as e:
            raise Refused(
                f"Network reach does not turn on here: {_mark()} cannot be made ({e.strerror}). It keeps this "
                "computer from sharing its computing power."
            ) from None
        try:
            self._one_job()  # again, now that a session sees the mark: one may have started since the first look
        except Refused:
            if not (Path.home() / ALONE).exists():  # it was not on before
                _mark().rmdir()
            raise
        with contextlib.suppress(OSError):
            (Path.home() / ALONE).touch()
        self._change(on=True)
        self.note("Switched on by this computer's person.")

    def _one_job(self) -> None:
        if where := self.shared():
            raise Refused(
                f"This computer shares its computing power ({where}), and a computer does one of the two. Remove it as "
                "a spare computer and delete that folder, as the account it belongs to or as administrator, or use "
                "another computer."
            )

    def turn_off(self, why: str = "Switched off by this computer's person.") -> None:
        self._change(on=False)
        self.note(why)
        self.tidy()

    # -------------------------------------------------------------- the log

    def note(self, *fields: str) -> None:
        stamp = time.strftime("%Y-%m-%d %H:%M:%SZ", time.gmtime(self.clock() / 1000))
        line = " | ".join([stamp, *(escaped(f) for f in fields)]) + "\n"
        fd = os.open(self.folder / "log.txt", os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)

    def _entry(
        self,
        rid: str,
        body: dict | None,
        end: str,
        o=None,
        back: int = 0,
        detail: str = "",
        had: dict | None = None,  # the logins stored when the command started; without it: now
    ) -> None:
        out = [rid]
        named = list((had or self.logins()).values())
        if body:
            out.append(f'ticket {body["ticket"]["id"]} "{body["ticket"]["title"]}"')
            if "allow" in body:
                out.append(f"allowed by {body['allow']['by']}")
                out.append(f"customer's ok until {body['ok']['until']}")
        out.append(end + (f" ({detail})" if detail else ""))
        if body and "command" in body["args"]:
            out.append(f"command: {body['args']['command']}")
            out.append(f"asked for: {', '.join(body['args']['addresses'])}")
        if o is not None:
            tried = [r["address"] for r in o.reached if not r["allowed"]] + [
                f"{_name(n, named)} (name)" for n in o.names
            ]
            out.append(f"reached: {', '.join(r['address'] for r in o.reached if r['allowed']) or 'nothing'}")
            out.append(f"blocked: {', '.join(tried) or 'nothing'}")
            out.append(f"sent back: {back} bytes")
        # a command can put a login anywhere it can write: into a name it looks up, into an error text
        for v in sorted(named, key=len, reverse=True):
            out = [re.sub(re.escape(v), HIDDEN, x, flags=re.IGNORECASE) for x in out]
        self.note(*out)

    # -------------------------------------------------------------- one request

    def _read_request(self, env: object, k: dict) -> dict:
        """The request, or Bad: then nobody gets an answer (§5, first row)."""
        m = trust.read_request(env, k)
        now = self.clock()
        if not m["created_ms"] <= m["expires_ms"] <= m["created_ms"] + wire.LIFE_MS:
            raise wire.Bad("bad_field", "its times are wrong")
        # one from the future could come again when its id is no longer kept
        if now > m["expires_ms"] + wire.SLACK_MS or m["created_ms"] > now + FUTURE_MS:
            raise wire.Bad("expired", "too old, or this computer's clock is wrong")
        return m

    def _sealed(self, sealed: dict) -> bytes:
        if "inline" in sealed:
            return msgsig.b64url_decode_strict(sealed["inline"])
        if self.link is None or sealed["size"] > mc.INLINE_MAX * 2:  # a request is never larger
            raise wire.Bad("bad_field", "sealed")
        data = self.link.fetch(sealed["blob_id"], sealed["size"])
        if len(data) != sealed["size"] or hashlib.sha256(data).hexdigest() != sealed["sha256"]:
            raise wire.Bad("wrong_file", "the file is not the one the message names")
        return data

    def take(self, env: object) -> str | None:
        """Do what this envelope asks, to its end. Returns the request's id when there is an answer to send."""
        rid = "no id"
        try:
            k = self._read("keys.json")
            m = self._read_request(env, k)
            rid = m["id"]
            self._renew_mark()
            with self._state() as st:
                if rid in st["seen"]:
                    raise wire.Bad("replayed", "came a second time")
                st["seen"][rid] = {
                    "at_ms": self.clock(), "action": m["action"], "key": k["workspace"]["sign_key"],
                }  # fmt: skip
            about = wire.info("req", rid, m["from"], m["to"], m["action"])
            body, rest = wire.open_sealed(trust.seal_keys(k), about, self._sealed(m["sealed"]))
        except (wire.Bad, ValueError, OSError, Refused) as e:
            why = str(e).partition(": ")[2] or str(e)
            self._entry(rid, None, "no answer", detail=why)
            return None
        kind = "run_body" if m["action"] == "reach.run" else "end_body"
        good = not rest and (wire.run_body_ok(body) if kind == "run_body" else wire.fits(kind, body))
        if not good:
            self._entry(rid, None, "refused: bad_request")
            return self._answer(m, "refused", "bad_request")
        if m["action"] == "reach.end":
            return self._end(m, body)
        return self._run(m, body)

    def _end(self, m: dict, body: dict) -> str | None:
        tid = body["ticket"]["id"]
        with self._state() as st:
            st["ended"][tid] = max(m["created_ms"], st["ended"].get(tid, 0))
        until = time.monotonic() + 15
        while tid in self._running and time.monotonic() < until:  # its own thread stops it
            time.sleep(0.02)
        self._remove(tid)
        self._entry(m["id"], body, "reach ended for this ticket")
        return self._answer(m, "done")

    def _over(self, body: dict) -> bool:
        """Is this ticket's reach at its end, by any of the dates or by a message?"""
        now, a, s = self.clock(), body["allow"], self.settings()
        ended = self._read("state.json").get("ended", {}).get(body["ticket"]["id"], 0)
        return (
            not s["until"]
            or wire.over(s["until"], now)
            or wire.over(body["ok"]["until"], now)
            or now >= a["ends_ms"]
            or a["ends_ms"] > a["at_ms"] + wire.ALLOW_MS
            or ended > a["at_ms"]
        )

    def _refusal(self, body: dict) -> str | None:
        """The first check that fails, in the contract's order."""
        s, args = self.settings(), body["args"]
        if self.shared():
            return "wrong_kind"
        if s["on"] is not True:
            return "off"
        if self._over(body):
            return "ended"
        if not set(args["addresses"]) <= set(s["addresses"]):
            return "not_listed"
        if not set(args.get("logins", [])) <= set(self.logins()):
            return "no_login"
        return None

    def _still_theirs(self, rid: str, k: dict) -> bool:
        """Is the workspace still the checked one that sent this request? The relay can name another key any time, and
        `leave` takes the workspace away."""
        ws, key = k.get("workspace") or {}, self._read("state.json").get("seen", {}).get(rid, {}).get("key")
        return ws.get("checked") is True and key is not None and ws["sign_key"] == key

    def _stop(self, rid: str, body: dict, rev: int) -> str | None:
        """Asked again and again while a command runs. What the person takes back counts at once: the switch, an
        address of this command, any login that was stored when it started. So does another key of the workspace."""
        try:
            if not self._still_theirs(rid, self._read("keys.json")):
                return "off"
            s = self.settings()
            listed = set(body["args"]["addresses"]) <= set(s["addresses"])
            if s["on"] is not True or not listed or self._logins()["rev"] != rev:
                return "off"
            return "ended" if self._over(body) else None
        except Refused:  # settings nobody can read: never taken for on
            return "off"

    def _run(self, m: dict, body: dict) -> str | None:
        rid, tid, had = m["id"], body["ticket"]["id"], {"rev": -1, "values": {}}
        try:
            had = self._logins()
            why = self._refusal(body)
        except Refused:  # settings nobody can read: never taken for on
            why = "off"
        with self._lock:
            if why is None and tid in self._running:
                why = "busy"
            if why is None:
                self._running[tid] = rid
        if why:
            self._entry(rid, body, f"refused: {why}", had=had["values"])
            return self._answer(m, "refused", why)
        try:
            with self._state() as st:  # what a crash leaves behind tells the next start what ran
                seen = st["seen"].setdefault(rid, {"at_ms": self.clock(), "action": m["action"]})
                seen.update({"running": m, "body": body})
                # every login this ticket ever got: its work folder may hold it
                got = {*st["tickets"].get(tid, {}).get("given", []), *body["args"].get("logins", [])}
                a, ok = body["allow"], body["ok"]
                st["tickets"][tid] = {"ends_ms": a["ends_ms"], "until": ok["until"], "given": sorted(got)}
            if not self.belongs():  # removed here since the checks above
                self._entry(rid, body, "stopped: off", had=had["values"])  # `leave` took the stored ones
                return None
            return self._run_now(m, body, had)
        finally:
            with self._lock:
                self._running.pop(tid, None)
            if self._stop(rid, body, had["rev"]):
                self._remove(tid)

    def _run_now(self, m: dict, body: dict, stored: dict) -> str | None:
        rid, tid, args = m["id"], body["ticket"]["id"], body["args"]
        try:  # no command without its line in the log
            os.close(
                os.open(
                    self.folder / "log.txt", os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600
                )
            )
        except OSError:
            return self._answer(m, "failed", "no_sandbox")
        rev, had = stored["rev"], stored["values"]
        logins = {n: v for n, v in had.items() if n in args.get("logins", [])}
        work = self.folder / "tickets" / f"{tid}.{rev}.tar"
        work.parent.mkdir(exist_ok=True, mode=0o700)
        o = self.engine().run(
            self.folder / "system",
            args["command"],
            args["addresses"],
            name=f"orch-reach-{rid[3:].lower()}",
            env=logins,
            timeout_s=args["timeout_s"],
            files=args.get("files", []),
            files_most=mc.FILE_MAX,
            work=work,
            stop=lambda: self._stop(rid, body, rev),
        )
        if o.why in ("ended", "off"):
            self._entry(rid, body, f"stopped: {o.why}", o, had=had)
            return self._answer(m, "cancelled", o.why)
        # every stored login, not only the named ones: an earlier command may have left one in the work folder
        values = sorted((v.encode() for v in had.values()), key=len, reverse=True)
        got = (
            self._read("state.json").get("tickets", {}).get(tid, {}).get("given", [])
            if o.cut or o.why
            else []
        )
        given = [had[n].encode() for n in got if n in had]
        out, err = (_hide(x, values, given) for x in (o.out, o.err))
        cut = o.cut or max(len(out), len(err)) > wire.OUT_MOST
        out, err = out[: wire.OUT_MOST], err[: wire.OUT_MOST]
        files = [(n, d) for n, d in o.files if not any(v in d for v in values)]
        body_out = {
            "v": 1, "exit": o.exit, "ms": o.ms, "out_bytes": len(out), "err_bytes": len(err), "cut": cut,
            "reached": o.reached, "files": [{"name": n, "bytes": len(d)} for n, d in files],
        }  # fmt: skip
        data = out + err + b"".join(d for _, d in files)
        why = o.why
        if why is None and len(mc.frame(body_out, data)) > mc.FILE_MAX:
            why = "too_big"
        if why == "too_big":
            body_out["files"], data = [], out + err
        shown = None if why == "no_sandbox" else (body_out, data)
        rest = (
            f"{len(o.files) - len(files)} file(s) held a login and stayed here"
            if len(files) < len(o.files)
            else ""
        )
        end = f"failed: {why}" if why else f"done, exit {o.exit}"
        self._entry(rid, body, end, o, len(data) if shown else 0, o.detail or rest, had)
        return self._answer(m, "failed" if why else "done", why, shown)

    # -------------------------------------------------------------- the answer

    def _answer(
        self, m: dict, status: str, reason: str | None = None, shown: tuple[dict, bytes] | None = None
    ) -> str | None:
        """Made once and kept: the same bytes are sent until the relay has them. None: network reach was removed
        here meanwhile, so there is no key to sign with and nobody to send it."""
        k = self._read("keys.json")
        if "device" not in k:
            return None
        if shown and not (
            k["workspace"].get("seal") and self._still_theirs(m["id"], k)
        ):  # output goes to the key that asked, or nowhere
            status, reason, shown = "cancelled", "off", None
            self.note(m["id"], "the workspace has another key now", "sent back: 0 bytes")
        r = {
            "v": 1, "id": mc.new_id("ra_"), "from": k["device"], "to": m["from"], "type": "reach_result",
            "reply_to": m["id"], "status": status, "created_ms": self.clock(),
        }  # fmt: skip
        if reason:
            r["reason"] = reason
        if shown:
            about = wire.info("res", r["id"], r["from"], r["to"], m["action"])
            sealed = wire.seal(msgsig.b64url_decode_strict(k["workspace"]["seal"]), about, *shown)
            if len(sealed) <= mc.INLINE_MAX + len(mc.MAGIC) + mc.ENC_LEN + mc.TAG_LEN:
                r["sealed"] = {"inline": msgsig.b64url(sealed)}
            elif (blob := self._upload(sealed)) is None and not self.belongs():
                return None
            elif blob:
                r["sealed"] = {
                    "blob_id": blob,
                    "size": len(sealed),
                    "sha256": hashlib.sha256(sealed).hexdigest(),
                }
            else:
                r.update({"status": "failed", "reason": "upload_failed"})
                self.note(m["id"], "failed: upload_failed", "sent back: 0 bytes")
        env = trust.answer(k, r)
        with self._state() as st:
            st["answers"][m["id"]] = env
            seen = st["seen"].setdefault(m["id"], {"at_ms": self.clock(), "action": m["action"]})
            seen.pop("running", None)
            seen.pop("body", None)
        return m["id"] if self.belongs() else None

    def _upload(self, sealed: bytes) -> str | None:
        for wait in (0, 2, 5):
            time.sleep(wait)
            if not self.belongs():
                return None
            with contextlib.suppress(OSError, Refused):
                if self.link is not None:
                    return self.link.upload(sealed)
        return None

    def answers(self) -> dict[str, dict]:
        return dict(self._read("state.json").get("answers", {}))

    def sent(self, rid: str) -> None:
        with self._state() as st:
            st["answers"].pop(rid, None)

    # -------------------------------------------------------------- keeping order

    def begin(self) -> None:
        """At the start of the program: what ran when it was last cut off did not finish."""
        for rid, s in self._read("state.json").get("seen", {}).items():
            if "running" in s:
                self._entry(rid, s.get("body"), "failed: interrupted")
                self._answer(s["running"], "failed", "interrupted")
        self.tidy()

    def is_on(self) -> bool:
        s = self.settings()
        return s["on"] is True and bool(s["until"]) and not wire.over(s["until"], self.clock())

    def tidy(self) -> None:
        """Called again and again: the sandbox of a ticket whose reach is over goes, also when nobody says so."""
        now, off = self.clock(), not self.is_on()
        self._renew_mark()
        st, rev = self._read("state.json"), self._logins()["rev"]
        for tid, t in st.get("tickets", {}).items():
            if (off or now >= t["ends_ms"] or wire.over(t["until"], now)) and tid not in self._running:
                self._remove(tid)
        known = self._read("state.json").get("tickets", {})
        for p in (self.folder / "tickets").glob("*.tar"):  # by what is there, not only by what is noted
            tid, _, of = p.name.removesuffix(".tar").rpartition(".")
            if tid not in self._running and (tid not in known or of != str(rev)):
                p.unlink(missing_ok=True)
        old = any(now - x["at_ms"] > SEEN_MS for x in st.get("seen", {}).values())
        if old or any(now - at > ENDED_MS for at in st.get("ended", {}).values()):
            with self._state() as st:
                st["seen"] = {
                    r: x for r, x in st["seen"].items() if now - x["at_ms"] <= SEEN_MS or "running" in x
                }
                st["ended"] = {t: at for t, at in st["ended"].items() if now - at <= ENDED_MS}

    def _remove(self, tid: str) -> None:
        for p in (self.folder / "tickets").glob(f"{tid}.*.tar"):
            p.unlink(missing_ok=True)
        if tid in self._read("state.json").get("tickets", {}):
            with self._state() as st:
                st["tickets"].pop(tid, None)

    def _renew_mark(self) -> None:
        """While this account has network reach (`on` left its note), the mark for the machine stays fresh."""
        with contextlib.suppress(OSError):
            if (Path.home() / ALONE).exists():
                _make_mark()

    def belongs(self) -> bool:
        """False before a workspace is joined and after `leave`."""
        return "device" in self._read("keys.json")

    def _still_running(self) -> bool:
        """A command of any program on this folder, not only of this one: `leave` is its own program."""
        try:
            return any("running" in x for x in self._read("state.json").get("seen", {}).values())
        except Refused:  # nobody can read it: there is nothing to wait for
            return False

    # -------------------------------------------------------------- belonging to a workspace

    def make_keys(self) -> dict:
        """This computer's own keys, made once. Returns the public parts."""
        k = self._read("keys.json")
        if "seal" not in k:
            k.update(trust.new_keys(self.clock()))
            self._write("keys.json", k)
        return trust.public(k)

    def renew_seal(self) -> dict:
        with statefile.locked(self.folder / ".settings.lock", error=Refused):
            k = self._read("keys.json")
            new = trust.fresh_seal(k["seal"], self.clock())
            if new != k["seal"]:
                k["seal"] = new
                self._write("keys.json", k)
            return k

    def workspace_is(self, known: str | None, /, **new) -> bool:
        """What was learned about the workspace, for exactly the key it was learned with. False, and nothing is
        noted, when another key came in between (two programs, or the relay): `checked` never moves to it."""
        with statefile.locked(self.folder / ".settings.lock", error=Refused):
            k = self._read("keys.json")
            ws = k.get("workspace")
            if not ws or ws["sign_key"] != known:
                return False
            self._write("keys.json", {**k, "workspace": {**ws, **new}})
            return True

    def belong(self, device: str, ws: dict, **more) -> None:
        """The one workspace: its id, name, two public keys and `checked`. Another one only after `leave`."""
        k = self._read("keys.json")
        if k.get("workspace", {}).get("id") not in (None, ws["id"]):
            raise Refused(
                "This computer belongs to another workspace. Remove it there first: orch-reach leave"
            )
        self._write("keys.json", {**k, "device": device, "workspace": ws, **more})

    def leave(self) -> None:
        """Everything but the log goes: the log is the person's. A running command is stopped first."""
        self._change(on=False)
        until = time.monotonic() + LEAVE_S
        # its own program stops the command and writes its line
        while self._still_running() and time.monotonic() < until:
            time.sleep(0.05)
        with (  # both: whoever read one of these files a moment ago does not write it again
            statefile.locked(self.folder / ".settings.lock", wait=20, error=Refused),
            self._lock,
            statefile.locked(self.folder / ".state.lock", wait=20, error=Refused),
        ):
            for name in ("keys.json", "logins.json", "state.json", "settings.json"):
                (self.folder / name).unlink(missing_ok=True)
        for d in ("tickets", "system"):
            shutil.rmtree(self.folder / d, ignore_errors=True)
        with contextlib.suppress(OSError):
            (Path.home() / ALONE).unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            _mark().rmdir()
        self.note("Network reach was removed here. Only this log stays.")


def _hide(data: bytes, values: list[bytes], given: list[bytes]) -> bytes:
    """Without the logins. Where the output stopped early, also without the first part of one at its end: only of the
    `given` ones, else a command could try out the letters of a login it does not have."""
    for v in values:
        data = data.replace(v, HIDDEN.encode())
    part = max((n for v in given for n in range(1, len(v)) if data.endswith(v[:n])), default=0)
    return data[: len(data) - part]


def _name(name: str, logins: list[str]) -> str:
    """A looked-up name for the log. The dots between its parts do not make a login another text."""
    flat = name.replace(".", "").lower()
    return HIDDEN if any(v.replace(".", "").lower() in flat for v in logins if v.strip(".")) else name


def settings_text(c: Computer) -> str:
    """What the person sees."""
    s, k = c.settings(), c._read("keys.json")
    ws = k.get("workspace") or {}
    return json.dumps(
        {"on": s["on"], "until": s["until"], "addresses": s["addresses"], "programs": s["programs"],
         "logins": sorted(c.logins()), "workspace": ws.get("name"), "checked": bool(ws.get("checked"))},
        ensure_ascii=False, indent=2,
    )  # fmt: skip
