"""The Personal page: a loopback server behind the dashboard.

Notes are private, so every /api/ request (read or write) must come through the dashboard, which vouches that the
person sent it (`X-Orch-Person`, checked against the core's vouch key), and pass the shared UI origin fence. The
dashboard gives that vouch only for the owner's own ways in (ORCH-3948); another signed-in person, vouched only
to read (`X-Orch-Reader`), is told whose Personal it is. Opened any other way, the page says to open Personal
from the dashboard. Reads and writes call the same code as the CLI
(api.py), as the person: helpers never reach Personal through this page.
"""

from __future__ import annotations

import base64
import binascii
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from functools import partial
from http.server import BaseHTTPRequestHandler
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs

from orch.httpaccept import PageServer

from . import api, store
from . import calendar as cal_mod
from . import whatsapp as wa_mod
from .store import Refused

DEFAULT_PORT = 8433
MAX_BODY = 16384  # what the dashboard passes on to an add-on page in one request
# A chat export reaches the page server in parts (base64 in JSON, each under MAX_BODY) and is put together in
# memory only: nothing of it is written to disk before it is read as a chat.
UPLOAD_PART = 11400
UPLOAD_MAX = 20 * 1024 * 1024
UPLOAD_KEEP = 600  # seconds without a new part
UPLOADS_AT_ONCE = 3
TOO_LARGE = "This file is too large for the page (over 20 MB). Export the chat without media and try again."
UPLOAD_LOST = "The file did not arrive whole. Add the chat export again."
_UPLOADS: dict[str, dict] = {}
_UPLOADS_LOCK = threading.Lock()
KIT_FILES = (
    "frame.js",
    "tokens.css",
    "components.css",
    "motion.css",
    "interaction.css",
    "widgets.css",
    "icons.js",
    "overlay.js",
    "select.js",
    "components.js",
    "widgets.js",
)
WEB_FILES = ("index.html", "personal.js")
PLAIN = "text/plain; charset=utf-8"
TYPES = {"html": "text/html; charset=utf-8", "css": "text/css; charset=utf-8", "js": "text/javascript"}
PREFIX = re.compile(r"/addon/[a-z][a-z0-9-]{1,31}")
CSP = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'"
FROM_DASHBOARD = "Open Personal from the dashboard: orch start, then Add-ons > Personal."
# A person signed in to the dashboard who is not its owner (ORCH-3948): Personal is the owner's alone.
NOT_YOURS = "Only {who} can open Personal here. You are signed in as someone else."
NOT_YOURS_NOBODY = "the person who runs this workspace"
OPS = (
    "add",
    "remove",
    "folder",
    "rules",
    "use",
    "to_inbox",
    "to_inbox_undo",
    "way_on",
    "way_off",
    "way_check",
    "cal_level",
    "cal_moves",
    "cal_allow",
    "cal_check",
    "cal_accept",
    "cal_decline",
    "meet_pickup",
    "meet_companion",
    "meet_service",
    "meet_agree",
    "meet_tickets",
    "meet_delete",
    "inbox_source",
    "inbox_add_source",
    "inbox_throw_away",
    "wa_start",
    "wa_part",
    "wa_finish",
    "wa_helpers",
    "wa_delete",
    "mac_feature",
    "mac_code_b",
)
INBOX = ("mail", "messages")


def _web(name: str) -> bytes:
    return resources.files("orch_personal").joinpath("web", name).read_bytes()


def _kit(name: str) -> bytes | None:
    try:
        import orch_ui

        return (Path(orch_ui.__file__).parent / "static" / name).read_bytes()
    except (ImportError, OSError, TypeError):
        return None


def _vouch_key(root: Path) -> str | None:
    try:
        from orch.pagesession import vouch_key

        return vouch_key(root) or None
    except Exception:  # noqa: BLE001 - no core key: nobody is vouched for
        return None


def _read_vouch_key(root: Path) -> str | None:
    try:
        from orch.pagesession import read_vouch_key

        return read_vouch_key(root) or None
    except Exception:  # noqa: BLE001 - no core key: nobody is vouched for
        return None


def _owner_name(root: Path) -> str:
    """The owner's name from the workspace's people list, or "" when there is none (or it cannot be read)."""
    try:
        from orch import people

        p = people.owner(people.load(root))
    except Exception:  # noqa: BLE001 - no list, a broken one or no core: no name to show
        return ""
    name = p.get("name") if p else None
    return name.strip() if isinstance(name, str) else ""


def _person() -> api.Who:
    try:
        name = getpass.getuser()
    except Exception:  # noqa: BLE001
        name = "user"
    return api.Who(helper=False, by=api.login_actor(name))


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def __init__(self, *args, root: Path, vouch=None, read_vouch=None, **kwargs):
        self.root = root
        self.vouch = vouch if vouch is not None else (lambda: _vouch_key(root))
        self.read_vouch = read_vouch if read_vouch is not None else (lambda: _read_vouch_key(root))
        self.nonce = os.environ.get("ORCH_PERSONAL_NONCE", "")
        super().__init__(*args, **kwargs)

    def log_message(self, *args):
        pass

    def _send(self, code: int, body: bytes, ctype: str = PLAIN) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data, code: int = 200) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False).encode(), "application/json")

    def _vouched(self) -> bool:
        sent = self.headers.get("X-Orch-Person") or ""
        key = self.vouch()
        return bool(key and sent) and hmac.compare_digest(sent.encode(), key.encode())

    def _read_vouched(self) -> bool:
        """The dashboard vouches only that a signed-in person reads (X-Orch-Reader): someone who is not the owner
        (the owner's own ways in get X-Orch-Person, ORCH-3948)."""
        sent = self.headers.get("X-Orch-Reader") or ""
        key = self.read_vouch()
        return bool(key and sent) and hmac.compare_digest(sent.encode(), key.encode())

    def _not_vouched(self):
        """No /api/ without the owner's vouch. A signed-in person who is not the owner learns whose Personal it
        is (ORCH-3948); anyone else is told to open it from the dashboard."""
        if self._read_vouched():
            owner = _owner_name(self.root)
            return self._json({"error": NOT_YOURS.format(who=owner or NOT_YOURS_NOBODY), "owner": owner}, 403)
        return self._send(403, FROM_DASHBOARD.encode())

    def _fence(self, method: str, api_call: bool) -> str | None:
        try:
            from orch_ui.origin import check_request
        except ImportError:
            return "Personal is not available in this install."
        port = self.server.server_address[1]
        why = check_request(method, self.headers, port, api=api_call, signed_in=self._vouched())
        if method == "POST" and self.headers.get("Origin") is None:
            return why or "This request was refused (no origin)."
        return why

    def _refuse(self):
        why = self._fence(self.command, True)
        return self._send(403, why.encode()) if why else self._send(405, b"not allowed")

    do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = do_TRACE = do_CONNECT = _refuse

    def do_GET(self):
        path, _, query = self.path.partition("?")
        is_api = path.startswith("/api/")
        why = self._fence("GET", is_api or path == "/ready")
        if why:
            return self._send(403, why.encode())
        if path == "/ready" and self.nonce:
            challenge = query.partition("c=")[2]
            if not re.fullmatch(r"[0-9a-f]{32,64}", challenge):
                return self._send(404, b"not found")
            mac = hmac.new(self.nonce.encode(), challenge.encode(), hashlib.sha256).hexdigest()
            return self._json({"pid": os.getpid(), "mac": mac})
        if is_api:
            if not self._vouched():
                return self._not_vouched()
            return self._api_get(path, parse_qs(query))
        if path in (
            "/",
            "/notes",
            "/calendar",
            "/parts",
            "/meetings",
            "/mail",
            "/messages",
        ):  # the screens: one page, the path picks the first screen
            prefix = self.headers.get("X-Forwarded-Prefix") or ""
            prefix = prefix if PREFIX.fullmatch(prefix) else ""
            return self._send(200, _web("index.html").replace(b"__P__", prefix.encode()), TYPES["html"])
        if path.startswith("/kit/") and path[5:] in KIT_FILES:
            body = _kit(path[5:])
            return (
                self._send(404, b"not found")
                if body is None
                else self._send(200, body, TYPES[path.rsplit(".", 1)[1]])
            )
        if path.startswith("/web/") and path[5:] in WEB_FILES:
            return self._send(200, _web(path[5:]), TYPES[path.rsplit(".", 1)[1]])
        return self._send(404, b"not found")

    def _api_get(self, path: str, q: dict):
        one = lambda k: (q.get(k) or [""])[0][:300]
        who = _person()
        try:
            if path == "/api/today":
                return self._json(api.today(self.root, who))
            if path == "/api/notes":
                num = lambda k: int(one(k)) if one(k).isascii() and one(k).isdigit() else None
                return self._json(
                    api.notes_list(self.root, who, one("group") or None, num("limit"), num("offset") or 0)
                )
            if path == "/api/find":
                return self._json(api.notes_find(self.root, who, one("q")))
            if path == "/api/note":
                return self._json(api.notes_show(self.root, who, one("id")))
            if path == "/api/meetings":
                return self._json(api.meetings_list(self.root, who))
            if path == "/api/meeting":
                return self._json(api.meetings_show(self.root, who, one("id")))
            if path in ("/api/mail", "/api/messages"):
                return self._json(api.inbox_page(self.root, who, path[5:], one("fresh") == "1"))
            if path == "/api/messages/whatsapp":
                before = int(one("before")) if one("before").isascii() and one("before").isdigit() else None
                return self._json(api.wa_show(self.root, who, one("id"), None, before))
            if path in ("/api/mail/one", "/api/messages/one"):
                return self._json(api.inbox_show(self.root, who, path[5:].split("/")[0], one("id")))
            if path in ("/api/mail/find", "/api/messages/find"):
                return self._json(api.inbox_find(self.root, who, path[5:].split("/")[0], one("q")))
            if path in ("/api/mail/accounts", "/api/messages/accounts"):
                return self._json(api.inbox_accounts(self.root, who, path[5:].split("/")[0], one("way")))
            if path == "/api/rules":
                parts = store.settings(self.root)["parts"]
                return self._json(
                    {
                        "notes": parts.get("notes"),
                        "meetings": parts.get("meetings"),
                        "mail": parts.get("mail"),
                        "messages": parts.get("messages"),
                        "read": store.READ_WORDS,
                        "write": store.WRITE_WORDS,
                    }
                )
            if path == "/api/calendar":
                p = store.settings(self.root)["parts"].get("calendar")
                if not p or not p["on"]:
                    return self._json({"on": False})
                frm = one("from") or None
                days = 1 if one("days") == "1" else 7
                return self._json(
                    {
                        "on": True,
                        "state": cal_mod.state(self.root),
                        "week": api.calendar_week(self.root, who, frm, days),
                        "levels": cal_mod.LEVEL_WORDS,
                        "moves_words": cal_mod.MOVES_WORDS,
                    }
                )
            if path == "/api/tickets":
                return self._json({"tickets": _open_tickets(self.root)})
            if path == "/api/mac":  # This Mac (ORCH-4453): the Macs, the second lock, code A
                return self._json(_mac_page(self.root))
        except Refused as e:
            return self._json({"error": str(e)}, 409)
        except Exception:  # noqa: BLE001 - never drop the connection without an answer
            return self._json({"error": SOMETHING_WENT_WRONG}, 500)
        return self._send(404, b"not found")

    def do_POST(self):
        path = self.path.partition("?")[0]
        if path != "/api/act":
            return self._refuse()
        why = self._fence("POST", True)
        if why:
            return self._send(403, why.encode())
        if self.headers.get("Sec-Fetch-Site") not in ("same-origin", "none"):
            return self._send(403, b"This request came from another website and was refused.")
        if not self._vouched():
            return self._not_vouched()
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._send(415, b"send JSON")
        try:
            n = int(self.headers.get("Content-Length") or "")
            body = json.loads(self.rfile.read(n)) if 0 < n <= MAX_BODY else None
        except (ValueError, OSError, RecursionError):
            body = None
        if (
            not isinstance(body, dict)
            or body.get("op") not in OPS
            or not isinstance(body.get("args", {}), dict)
        ):
            return self._send(400, b"That request could not be read.")
        try:
            return self._json({"result": _act(self.root, body["op"], body.get("args") or {})})
        except Refused as e:
            return self._json({"error": str(e)}, 409)
        except Exception:  # noqa: BLE001 - never drop the connection without an answer
            return self._json({"error": SOMETHING_WENT_WRONG}, 500)


SOMETHING_WENT_WRONG = "That did not work. Try again in a moment; if it keeps failing, run orch doctor."


def _s(args: dict, key: str) -> str:
    v = args.get(key)
    if not isinstance(v, str) or not v.strip() or len(v) > 1000:
        raise Refused("Something is missing in that click. Reload the page and try again.")
    return v


def _act(root: Path, op: str, args: dict):
    who = _person()
    if op == "add":
        return api.add_part(root, who, _s(args, "part"))
    if op == "remove":
        api.remove_part(root, who, _s(args, "part"))
        return {"on": False}
    if op == "folder":
        path = _s(args, "path")
        # ORCH-6912: said before it is chosen; "Use it anyway" sends the same click again with `anyway`
        if (
            args.get("anyway") is not True
            and Path(os.path.expanduser(path.strip())).is_dir()
            and (inside := api.folder_in_workspace(root, path))
        ):
            return {"inside": inside, "text": api.IN_WORKSPACE}
        return api.set_folder(root, who, path)
    if op == "rules":
        read, write = args.get("read"), args.get("write")
        part = args.get("part", "notes")
        if part not in ("notes", "meetings", *INBOX):
            raise Refused("Something is missing in that click. Reload the page and try again.")
        return api.set_rules(
            root,
            who,
            part,
            read if isinstance(read, str) else None,
            write if isinstance(write, str) else None,
        )
    if op in ("way_on", "way_off"):
        return api.way_turn(root, who, _s(args, "way"), op == "way_on")
    if op == "way_check":
        return api.way_check(root, who, _s(args, "way"))
    if op == "cal_level":
        return api.calendar_rule(root, who, _s(args, "id"), _s(args, "level"), None)
    if op == "cal_moves":
        return api.calendar_rule(root, who, None, None, _s(args, "moves"))
    if op == "cal_allow":
        return api.calendar_allow(root, who)
    if op == "cal_check":
        return api.calendar_check(root, who)
    if op in ("cal_accept", "cal_decline"):
        return api.calendar_answer(root, who, _s(args, "id"), op == "cal_accept")
    if op == "use":
        ticket = _s(args, "ticket")
        if (
            not re.fullmatch(r"t_[a-z0-9]{6,16}", ticket)
            or not (root / ".orch" / "tickets" / f"{ticket}.json").is_file()
        ):
            raise Refused("That ticket is not there any more. Reload the page and pick another.")
        part = args.get("part") if args.get("part") in ("meetings", *INBOX) else "notes"
        days = [args.get(k) for k in ("since", "until")]
        if any(d is not None and not isinstance(d, str) for d in days):
            raise Refused("Something is missing in that click. Reload the page and try again.")
        return api.use(
            root,
            who,
            ticket,
            part,
            _s(args, "id"),
            days[0] or None,
            days[1] or None,
            args.get("preview") is True,
        )
    if op == "to_inbox":  # ORCH-4006: Send to Inbox (a mail, read only)
        return api.to_orch_inbox(root, who, _s(args, "id"))
    if op == "to_inbox_undo":  # ORCH-4006: Undo of Send to Inbox
        return api.undo_orch_inbox(root, who, _s(args, "id"))
    if op in ("inbox_source", "inbox_add_source", "inbox_throw_away"):
        part = args.get("part")
        if part not in INBOX:
            raise Refused("Something is missing in that click. Reload the page and try again.")
        if op == "inbox_add_source":
            return api.inbox_add_source(root, who, part, _s(args, "template"))
        if op == "inbox_throw_away":
            return api.inbox_throw_away(root, who, part, _s(args, "id"))
        helpers = args.get("helpers") if isinstance(args.get("helpers"), bool) else None
        accounts = args.get("accounts")
        if accounts is not None and (
            not isinstance(accounts, list) or not all(isinstance(a, str) and len(a) <= 120 for a in accounts)
        ):
            raise Refused("Something is missing in that click. Reload the page and try again.")
        return api.inbox_source(root, who, part, _s(args, "way"), helpers, accounts)
    if op == "wa_start":
        return _upload_start(args.get("size"))
    if op == "wa_part":
        return _upload_part(_s(args, "id"), args.get("n"), args.get("data"))
    if op == "wa_finish":
        return _upload_finish(root, who, args)
    if op == "wa_helpers":
        return api.wa_helpers(root, who, _s(args, "id"), args.get("on") is True)
    if op == "wa_delete":
        return api.wa_delete(root, who, _s(args, "id"))
    if op == "meet_pickup":
        return api.meetings_pickup(root, who)
    if op == "meet_companion":
        return api.meetings_setup_companion(root, who)
    if op == "meet_service":
        if args.get("off") is True:
            return api.meetings_service(root, who, None, None, True)
        if args.get("relay") is True:
            return api.meetings_service(root, who, None, None, False, relay=True)
        return api.meetings_service(root, who, _s(args, "url"), _s(args, "key"), False)
    if op == "meet_agree":
        return api.meetings_agree(root, who, _s(args, "key"), args.get("yes") is True)
    if op == "meet_delete":
        return api.meetings_delete(root, who, _s(args, "id"), args.get("from_tickets") is True)
    if op == "meet_tickets":
        steps = args.get("steps")
        if steps is not None and (
            not isinstance(steps, list) or not all(isinstance(n, int) and 0 < n < 100 for n in steps)
        ):
            raise Refused("Something is missing in that click. Reload the page and try again.")
        return api.meetings_tickets(root, who, _s(args, "id"), steps)
    if op == "mac_feature":  # the second lock, one switch per feature
        from . import mac as mac_mod

        api.need_person(who, "change what helpers may ask your Mac")
        on = args.get("on")
        if not isinstance(on, bool):
            raise Refused("Something is missing in that click. Reload the page and try again.")
        mac_mod.set_feature(root, _s(args, "feature"), on)
        return _mac_page(root, fresh=False)
    if op == "mac_code_b":  # the key check: code B from the Mac, typed here
        from . import mac as mac_mod

        api.need_person(who, "check your Mac's key")
        return mac_mod.check_code_b(root, _s(args, "code"))
    raise Refused("Unknown action.")


def _mac_page(root: Path, fresh: bool = True) -> dict:
    """What the This Mac part shows: on/off, the Macs, code A while a check waits, and the feature switches."""
    from . import mac as mac_mod

    part = store.settings(root)["parts"].get("mac") or {}
    out = {
        "features": [
            {"id": f, "label": mac_mod.ACTIONS[acts[0]][0], "on": mac_mod.feature_on(part, f)}
            for f, acts in mac_mod.FEATURES.items()
        ],
    }
    if not part.get("on"):
        return {**out, "on": False, "macs": [], "code": None}
    if not fresh:
        return {**out, "on": True}
    try:
        got = mac_mod.status(root)
    except Refused as e:  # the relay is not reachable or not set up: show the part, say why
        got = {"on": True, "macs": [], "code": None, "problem": str(e)}
    try:
        lately = mac_lately(root)
    except Exception:  # noqa: BLE001 - odd saved requests never hide the page
        lately = []
    return {**out, **got, "workspace": mac_mod._ws_name(root), "lately": lately}


# how a request to the Mac ended, in the person's words (the Activity list of This Mac)
_ENDED = {
    "done": "done",
    "refused": "you said no on the Mac",
    "failed": "allowed, but it did not work on the Mac",
    "expired": "you did not answer on the Mac in time",
    "cancelled": "cancelled",
    "not_delivered": "your Mac did not answer",
    "no_answer": "your Mac did not answer",
    "unreadable": "the answer could not be opened here",
    "refused_relay": "the relay refused it",
    "open": "waiting for your Mac",
}


def mac_lately(root: Path, days: int = 7, limit: int = 20) -> list[dict]:
    """What helpers asked the Mac in the last days, newest first: the feature, which Mac, how it ended, the ticket."""
    from . import mac as mac_mod

    since = mac_mod._now_ms() - days * 86_400_000
    st = mac_mod.load(root)
    # one row per watched session, not one per click or screen read in it
    quiet = ("mac.cancel", "mac.check", "mac.session_end", *mac_mod.SESSION_STEPS)
    rows = []
    recs = [r for r in st["requests"].values() if isinstance(r, dict)]
    for rec in sorted(recs, key=lambda r: -int(r.get("at_ms") or 0)):
        at = int(rec.get("at_ms") or 0)
        if at < since or rec.get("action") in quiet:
            continue
        label = mac_mod.ACTIONS.get(rec.get("action"), (None,))[0]
        if not label:
            continue
        ended = _ENDED.get(rec.get("state"), "waiting for your Mac")
        if rec.get("state") == "refused" and rec.get("decided") in ("rule", "off"):
            ended = "the rule on your Mac said no"
        m = st["macs"].get(rec.get("mac")) or {}
        rows.append(
            {
                "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at / 1000)),
                "what": label,
                "mac": m.get("name") or "Your Mac",
                "ended": ended,
                "ticket": rec.get("ticket") or None,
            }
        )
        if len(rows) >= limit:
            break
    return api._with_keys(root, rows)


def _upload_start(size) -> dict:
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        raise Refused("This file is empty. Add the chat export WhatsApp made.")
    if size > UPLOAD_MAX:
        raise Refused(TOO_LARGE)
    now = time.monotonic()
    with _UPLOADS_LOCK:
        for k in [k for k, u in _UPLOADS.items() if now - u["at"] > UPLOAD_KEEP]:
            del _UPLOADS[k]
        while len(_UPLOADS) >= UPLOADS_AT_ONCE:  # the oldest gives way: memory stays bounded
            del _UPLOADS[min(_UPLOADS, key=lambda k: _UPLOADS[k]["at"])]
        uid = secrets.token_hex(8)
        _UPLOADS[uid] = {"buf": bytearray(), "size": size, "parts": 0, "at": now}
    return {"id": uid, "part": UPLOAD_PART}


def _upload_part(uid: str, n, data) -> dict:
    if not isinstance(data, str) or not isinstance(n, int) or isinstance(n, bool):
        raise Refused(UPLOAD_LOST)
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise Refused(UPLOAD_LOST) from None
    with _UPLOADS_LOCK:
        u = _UPLOADS.get(uid)
        if not u or n != u["parts"] or not raw or len(raw) > UPLOAD_PART:
            _UPLOADS.pop(uid, None)
            raise Refused(UPLOAD_LOST)
        if len(u["buf"]) + len(raw) > u["size"]:
            del _UPLOADS[uid]
            raise Refused(UPLOAD_LOST)
        u["buf"] += raw
        u["parts"] += 1
        u["at"] = time.monotonic()
        return {"got": len(u["buf"])}


def _upload_finish(root: Path, who: api.Who, args: dict) -> dict:
    """Read the file that arrived as a chat. When the day/month order is unclear the file waits for the answer."""
    uid = _s(args, "id")
    with _UPLOADS_LOCK:
        u = _UPLOADS.get(uid)
        if not u or len(u["buf"]) != u["size"]:
            _UPLOADS.pop(uid, None)
            raise Refused(UPLOAD_LOST)
        data = bytes(u["buf"])
        u["at"] = time.monotonic()
    name = args.get("name") if isinstance(args.get("name"), str) else ""
    dates = args.get("dates") if args.get("dates") in ("dmy", "mdy") else None
    keep = False
    try:
        return api.wa_import(root, who, data, name[:300], None, False, dates)
    except wa_mod.Unsure as e:
        keep = True
        return {"ask": "dates", "sample": e.sample, "dmy": e.dmy, "mdy": e.mdy}
    finally:
        if not keep:
            with _UPLOADS_LOCK:
                _UPLOADS.pop(uid, None)


def _open_tickets(root: Path) -> list[dict]:
    """Open tickets for Use in a ticket: read straight from the ticket files (plain JSON, R1.3), newest first."""
    from orch.tickets import STATUS_WORDS

    rows = []
    for f in (root / ".orch" / "tickets").glob("t_*.json"):
        try:
            t = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(t, dict) or t.get("status") in ("review", "done", "dropped"):
            continue
        rows.append(  # str(): a hand-edited value (a number, a list) never breaks the sort or the page
            {
                "id": f.stem,
                "key": str(t.get("key") or ""),
                "title": str(t.get("title") or "")[:120],
                "status": str(t.get("status") or ""),
                "status_word": STATUS_WORDS.get(str(t.get("status") or ""), str(t.get("status") or "")),
                "updated": str(t.get("updated_at") or t.get("created_at") or ""),
            }
        )
    rows.sort(key=lambda r: r["updated"], reverse=True)
    return rows[:30]


def make_server(root: Path, port: int = DEFAULT_PORT, vouch=None, read_vouch=None) -> PageServer:
    root = root.resolve()
    return PageServer(("127.0.0.1", port), partial(Handler, root=root, vouch=vouch, read_vouch=read_vouch))
