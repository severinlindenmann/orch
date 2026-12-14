"""Share a sheet by private link (ORCH-3173): `orch sheets share|unshare|pull` and the `--remote` client.

How it works (owner-approved plan, 5 Dec 2026):
- `share` deploys ONE publish app per sheet (`orch publish app`, stack python, auth = true). The app holds only that
  sheet, so a link can never reach another one. Its three keys go to the server with `orch publish env set` (piped,
  never on a command line or in the upload):
    edit key   -> the partner link "Look and change cells" (they type their name once)
    view key   -> the partner link "Only look" (every write refused by the app)
    helper key -> only for this workspace's `--remote` commands, never in a link
  A partner link is `<app's private link>#k=<edit or view key>`: publish checks its private link, the app checks the
  key. The key sits after `#`, so it never reaches a server log, and tickets drop `#k=` keys by themselves.
- From then on the shared copy counts: a local write is refused with the command that writes there (`--remote`).
  `pull` brings the shared copy (and who changed what) back into the workspace file.
- `share --reset` makes new keys and a new private link: every old link stops working at once.
  `unshare` pulls, then deletes the app; the sheet is only here again.
- The keys and the link are kept in `.orch/addons/sheets/shares.json` (0600, gitignored with the add-on's state).
  The ticket the sheet is on gets the app's plain address only (no key), so no question is needed for it.
"""

from __future__ import annotations

import contextlib
import json
import re
import secrets
import shutil
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import book, orchcli, runfiles, safety, store

APP = Path(__file__).resolve().parent / "app"
KEYS = {"edit": "SHEET_EDIT_KEY", "view": "SHEET_VIEW_KEY", "helper": "SHEET_HELPER_KEY"}
KIT = ("tokens.css", "components.css", "interaction.css", "widgets.css")
MAX_SHARE_BYTES = 5 * 1024 * 1024  # owner plan, answer 4: 5 MB / 20,000 filled cells per shared sheet
MAX_SHARE_CELLS = 20_000
MAX_DOWNLOAD = 32 * 1024 * 1024
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,38}[a-z0-9]$")
TIMEOUT = 60


class Refused(Exception):
    def __init__(self, message: str, code: str = "refused"):
        super().__init__(message)
        self.code = code


# ---------- the keys kept here ----------


def _shares_path(root: Path) -> Path:
    return store._state(root) / "shares.json"


def _shares(root: Path, strict: bool = False) -> dict:
    """shares.json. Every writer passes strict=True: a broken file is refused, never written over (ORCH-3854)."""
    return store.read_list(Path(root) / store.STATE / "shares.json", strict)


def _save_shares(root: Path, data: dict) -> None:
    runfiles.write_json(_shares_path(root), data)  # mkstemp: 0600


def share_of(root: Path, sid: str) -> dict | None:
    s = _shares(root).get(sid)
    return s if isinstance(s, dict) and s.get("app") and s.get("keys") else None


def new_key() -> str:
    """43 random url-safe characters (256 bits). Never one publish would drop on the way (orp_, apv_)."""
    while True:
        k = secrets.token_urlsafe(32)
        if "orp_" not in k.lower() and "apv_" not in k.lower():
            return k


def app_name(sid: str) -> str:
    """sheet-<id>-<6 random hex>: unique on the server and not guessable from the sheet's name alone."""
    base = re.sub(r"-+", "-", sid[:26]).strip("-") or "s"
    name = f"sheet-{base}-{secrets.token_hex(3)}"
    assert NAME_RE.match(name)
    return name


def partner_link(share: dict, can: str) -> str:
    return f"{share['link']}#k={share['keys']['edit' if can == 'change' else 'view']}"


def plain_url(link: str) -> str:
    """The app's address without its private link token and without a key: safe on a ticket."""
    u = urllib.parse.urlsplit(link)
    return urllib.parse.urlunsplit((u.scheme, u.netloc, u.path, "", ""))


# ---------- the bundle ----------


def _kit_dir() -> Path:
    try:
        import orch_ui
    except ImportError:
        raise Refused(
            "The page style of orch is missing in this install. Run orch update and try again."
        ) from None
    return Path(orch_ui.__file__).parent / "static"


# The partner page uses these master classes and plain elements only; the bundle carries just their rules (the
# whole master is 400 KB, and parts of it, such as the sign-in menu, read like secrets to publish's upload check).
_USED_CLASS = re.compile(
    r"\.(sheet-|sheets-page\b|change-|card\b|btn\b|chip\b|page\b|page-header|meta\b|stack\b|tabs\b|field\b|input\b|grow\b|"
    r"pad\b|wide\b|num\b|is-)"
)
_ELEMENT = re.compile(
    r"^(:root|html|body|\*|main|header|aside|section|form|label|h[1-3]|p|b|a|button|input|table|"
    r"thead|tbody|tr|th|td|ul|li|::selection|:focus-visible)([\s:.\[>+~,]|$)"
)
_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)


def _keep(selector: str) -> bool:
    for one in selector.split(","):
        one = one.strip()
        if not one or ".sidebar" in one or ".session" in one:
            continue
        if _ELEMENT.match(one) and not re.search(r"\.[A-Za-z]", one.split(":", 1)[0].split("[", 1)[0]):
            return True
        if _USED_CLASS.search(one):
            return True
    return False


def subset_css(css: str) -> str:
    """The rules of a master style file that the partner page can use (by selector), at-rule blocks kept around
    the rules they hold. Plain text processing: CSS braces never appear inside the master's values."""
    css = _COMMENT.sub("", css)
    out: list[str] = []
    i = 0
    while True:
        j = css.find("{", i)
        if j < 0:
            break
        head = css[i:j].rsplit(";", 1)[-1].strip()
        depth, k = 0, j
        while k < len(css):
            if css[k] == "{":
                depth += 1
            elif css[k] == "}":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        body = css[j + 1 : k]
        if head.startswith(("@media", "@container", "@supports", "@layer")):
            inner = subset_css(body)
            if inner:
                out.append(f"{head}{{{inner}}}")
        elif head.startswith(("@keyframes", "@property")) or not head.startswith("@") and _keep(head):
            out.append(f"{head}{{{body}}}")
        i = k + 1
    return "\n".join(out)


def _owner_name(root: Path) -> str:
    try:
        from orch import people

        o = people.owner(people.load(root)) or {}
        return str(o.get("name") or "")[:40]
    except Exception:  # noqa: BLE001 - the page just leaves "Shared by" out
        return ""


def build_bundle(root: Path, meta: dict, name: str, dest: Path) -> Path:
    """The app folder that `orch publish app` uploads: the server, the engine glue, the partner page, the master
    style files, and the sheet as it is now (seed/). Holds no key."""
    path = store._inside(root, meta["path"])
    if path is None:
        raise Refused(f"The file of {meta['id']} is gone ({meta['path']}).", "gone")
    data = path.read_bytes()
    if len(data) > MAX_SHARE_BYTES:
        raise Refused(f"{path.name} is larger than 5 MB; a shared sheet can be at most that.", "too_large")
    found = safety.parts(data)
    if found:
        raise Refused(
            safety.refusal(path, found).replace("Nothing was changed. ", "Nothing was shared. "), "refused"
        )
    model = book.load_bytes(data, store._state(root))
    hidden = [n for n in book.all_tabs(model) if n not in book.tab_names(model)]
    if hidden:
        raise Refused(
            f"{path.name} has hidden tabs ({', '.join(hidden)}); anyone with the link could read them. "
            "Show or delete them in Excel, then share again.",
            "refused",
        )
    filled = sum(1 for _ in model.get_all_cells())
    if filled > MAX_SHARE_CELLS:
        raise Refused(
            f"This sheet has {filled:,} filled cells; a shared sheet can have at most 20,000.", "too_large"
        )
    (dest / "web").mkdir(parents=True)
    (dest / "kit").mkdir()
    (dest / "seed").mkdir()
    shutil.copyfile(APP / "main.py", dest / "main.py")
    shutil.copyfile(Path(book.__file__), dest / "book.py")
    for f in ("partner.html", "partner.js"):
        shutil.copyfile(APP / "web" / f, dest / "web" / f)
    kit = _kit_dir()
    for f in KIT:
        css = (kit / f).read_text(encoding="utf-8")
        (dest / "kit" / f).write_text(css if f == "tokens.css" else subset_css(css), encoding="utf-8")
    # the shared copy is the workbook as the engine writes it: cells, formulas and formats only (no author names,
    # file properties or other parts of the original travel to the server)
    (dest / "seed" / "sheet.xlsx").write_bytes(bytes(model.to_xlsx()))
    seed = {
        "rev": int(meta.get("rev") or 0),
        "title": meta.get("title") or meta["id"],
        "by": _owner_name(root),
    }
    (dest / "seed" / "state.json").write_text(json.dumps(seed), encoding="utf-8")
    (dest / "requirements.txt").write_text("ironcalc>=0.9.1,<0.10\n", encoding="utf-8")
    (dest / "app.toml").write_text(
        f'name = "{name}"\nabout = "Shared sheet (orch sheets)"\nstack = "python"\n'
        'start = "python3 main.py"\nhealth = "/health"\nstore = "json"\nauth = true\n',
        encoding="utf-8",
    )
    return dest


# ---------- share, reset, unshare ----------


def _mark(root: Path, sid: str, shared: bool, app: str | None) -> None:
    with store.writing(root):
        reg = store._registry(root, strict=True)
        meta = store.get(root, sid) or {}
        cur = reg.get(sid) if isinstance(reg.get(sid), dict) else {"path": meta.get("path")}
        cur["shared"] = shared
        if app:
            cur["app"] = app
        else:
            cur.pop("app", None)
        reg[sid] = cur
        store._write_registry(root, reg)


def _on_ticket(root: Path, meta: dict, url: str) -> str | None:
    """The app's plain address (no key) as a reference on the sheet's ticket; None when it has none or it fails."""
    t = meta.get("ticket_key") or meta.get("ticket")
    if not t:
        return None
    try:
        orchcli.call(root, "ref", "add", t, url, "--title", f"Shared sheet: {meta['title']}"[:120])
    except orchcli.Refused:
        return None
    return t


def _keys_for(can: str) -> dict:
    """A share that only looks has no edit key at all: the app then refuses every partner write (ORCH-3173 review)."""
    return {r: new_key() for r in KEYS if not (r == "edit" and can == "look")}


def _set_keys(root: Path, app: str, keys: dict) -> None:
    for role, var in KEYS.items():
        if role in keys:
            orchcli.call(root, "publish", "env", "set", app, var, stdin=keys[role], timeout=TIMEOUT)
        else:
            orchcli.call(root, "publish", "env", "unset", app, var, timeout=TIMEOUT)


@contextlib.contextmanager
def _sharing(root: Path):
    """One share, reset or unshare at a time in this workspace (a deploy takes a while): two at once would make
    two apps, and the one not kept here could never be closed."""
    d = store._state(root) / "sharing"
    runfiles.mkdir_private(d, root)
    with safety.write_lock(d, timeout=600):
        yield


def share(
    root: Path,
    sid: str,
    can: str = "change",
    days: int | None = None,
    private: bool = False,
    reset: bool = False,
) -> dict:
    meta = store.get(root, sid)
    if meta is None:
        raise Refused(f"There is no sheet called {sid}. See the sheets with orch sheets list.", "not_found")
    with _sharing(root):
        # both lists must be readable before anything is made: a new app whose keys cannot be kept here could
        # never be closed (ORCH-3854)
        _shares(root, strict=True)
        store._registry(root, strict=True)
        cur = share_of(root, sid)
        if cur:
            return _change_share(root, sid, cur, can, days, private, reset)
        if reset:
            raise Refused(f"{sid} is not shared. Share it with orch sheets share {sid}.", "not_found")
        return _new_share(root, sid, meta, can, days, private)


def _change_share(
    root: Path, sid: str, cur: dict, can: str, days: int | None, private: bool, reset: bool
) -> dict:
    """An existing share: the same link, or with --reset new keys and a new private link (the old ones stop).
    Settings given (--days, --private-network) are applied, never silently dropped."""
    shared_can = cur.get("can", "change")
    if can == "change" and shared_can == "look" and not reset:
        raise Refused(
            f"{sid} is shared to look only. For a link that can change cells, make new links (the old ones stop): "
            f"orch sheets share {sid} --reset",
            "refused",
        )
    settings = []
    if days:
        settings += ["--days", str(days)]
    if private and not cur.get("private"):
        settings += ["--private"]  # publish gives a new private link when the reach changes
    if reset:
        keys = _keys_for(can)
        _set_keys(root, cur["app"], keys)  # the app restarts with them: the old keys stop now
        cur.update(keys=keys, can=can, cap=None, reset_at=int(time.time()))
        _store_share(root, sid, cur)  # kept at once: a failure below never leaves the old keys here
        settings += ["--new-token"]
    if settings:
        res = orchcli.call(root, "publish", "settings", cur["app"], *settings, timeout=TIMEOUT)
        if isinstance(res, dict):
            if res.get("link") and "token=" in res["link"]:
                cur.update(link=res["link"], url=plain_url(res["link"]), cap=None)
            cur["expires_at"] = res.get("expires_at", cur.get("expires_at"))
        cur["private"] = bool(cur.get("private") or private)
        _store_share(root, sid, cur)
    if reset:
        store.record(
            root,
            {
                "sheet": sid,
                "by": "agent:sheets",
                "what": "share",
                "text": "made new links (old ones stopped)",
            },
        )
    return _answer(
        sid,
        cur,
        can if reset else ("look" if shared_can == "look" else can),
        "reset" if reset else "kept",
        None,
    )


def _new_share(root: Path, sid: str, meta: dict, can: str, days: int | None, private: bool) -> dict:
    name = app_name(sid)
    tmp = Path(tempfile.mkdtemp(prefix="orch-sheet-share-"))
    try:
        build_bundle(root, meta, name, tmp / name)
        args = ["publish", "app", str(tmp / name), "--auth"]
        args += ["--private"] if private else []
        args += ["--days", str(days)] if days else []
        res = orchcli.call(root, *args, timeout=300)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if not isinstance(res, dict) or not res.get("link") or "token=" not in res["link"]:
        _drop_app(root, name)
        raise Refused(
            "Publish did not give the sheet a private link. Nothing was shared; try again.", "refused"
        )
    keys = _keys_for(can)
    try:
        _set_keys(root, name, keys)
    except orchcli.Refused as e:
        _drop_app(root, name)
        raise Refused(f"The sheet's keys could not be set ({e}). Nothing was shared; try again.") from None
    entry = {
        "app": name,
        "link": res["link"],
        "url": plain_url(res["link"]),
        "keys": keys,
        "can": can,
        "expires_at": res.get("expires_at"),
        "shared_at": int(time.time()),
        "private": bool(private),
    }
    _store_share(root, sid, entry)
    _mark(root, sid, True, name)
    store.record(
        root,
        {
            "sheet": sid,
            "by": "agent:sheets",
            "what": "share",
            "text": "shared it by private link",
            "rev": int(meta.get("rev") or 0),
        },
    )
    return _answer(sid, entry, can, "shared", _on_ticket(root, meta, entry["url"]))


def _store_share(root: Path, sid: str, entry: dict) -> None:
    with store.writing(root):
        data = _shares(root, strict=True)
        data[sid] = entry
        _save_shares(root, data)


def _drop_app(root: Path, name: str) -> None:
    try:
        orchcli.call(root, "publish", "delete", name, timeout=TIMEOUT)
    except orchcli.Refused:
        pass


def _app_listed(root: Path, name: str) -> bool | None:
    """True / False from `orch publish list`; None when that list can't be had."""
    try:
        res = orchcli.call(root, "publish", "list", timeout=TIMEOUT)
    except orchcli.Refused:
        return None
    if not isinstance(res, dict) or not isinstance(res.get("apps"), list) or res.get("unreachable"):
        return None
    return any(isinstance(a, dict) and a.get("name") == name for a in res["apps"])


def _answer(sid: str, entry: dict, can: str, did: str, ticket: str | None) -> dict:
    out = {
        "sheet": sid,
        "did": did,
        "can": can,
        "link": partner_link(entry, can),
        "app": entry["app"],
        "expires_at": entry.get("expires_at"),
    }
    if ticket:
        out["ticket"] = ticket
    return out


def unshare(root: Path, sid: str, discard: bool = False) -> dict:
    with _sharing(root):
        return _unshare(root, sid, discard)


def _unshare(root: Path, sid: str, discard: bool) -> dict:
    # both lists must be writable before the link is closed: else the sheet stays marked shared with no app
    _shares(root, strict=True)
    store._registry(root, strict=True)
    cur = share_of(root, sid)
    if cur is None:
        raise Refused(f"{sid} is not shared.", "not_found")
    pulled = None
    if not discard:
        try:
            pulled = pull(root, sid)
        except Refused as e:
            raise Refused(
                f"The shared copy could not be brought back ({e}). Nothing was stopped. Try again, or stop sharing "
                f"without it: orch sheets unshare {sid} --discard",
                e.code,
            ) from None
    try:
        orchcli.call(root, "publish", "delete", cur["app"], timeout=TIMEOUT)
    except orchcli.Refused as e:
        # forget the keys here only when publish's own list says the app is gone; anything else keeps them
        if _app_listed(root, cur["app"]) is not False:
            raise Refused(
                f"Publish did not stop the link ({e}). Nothing was forgotten; try again in a moment."
            ) from None
    with store.writing(root):
        data = _shares(root, strict=True)
        data.pop(sid, None)
        _save_shares(root, data)
    _mark(root, sid, False, None)
    store.record(
        root, {"sheet": sid, "by": "agent:sheets", "what": "share", "text": "stopped sharing (links closed)"}
    )
    out = {"sheet": sid, "stopped": True, "revision": (pulled or {}).get("revision")}
    if (pulled or {}).get("made_plain"):
        out["made_plain"] = pulled["made_plain"]
    return out


# ---------- the remote copy ----------


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _open(req: urllib.request.Request, follow: bool = False):
    opener = urllib.request.build_opener() if follow else urllib.request.build_opener(_NoRedirect)
    return opener.open(req, timeout=TIMEOUT)


def _cap(root: Path, sid: str, share_: dict, fresh: bool = False) -> str:
    """The app's secret address (`/a/<name>/~<cap>/`), found once from its private link and kept. Publish
    answers the private link with a redirect there; only that redirect on the same server is trusted."""
    if share_.get("cap") and not fresh:
        return share_["cap"]
    link = urllib.parse.urlsplit(share_["link"])
    if (
        link.scheme != "https"
        and not share_.get("private")
        and link.hostname not in ("127.0.0.1", "localhost")
    ):
        raise Refused("The shared sheet's link is not https; orch sends its key only over https.", "refused")
    try:
        resp = _open(urllib.request.Request(share_["link"], method="GET"))
        loc = None
    except urllib.error.HTTPError as e:
        loc = e.headers.get("Location") if e.code in (301, 302, 303, 307, 308) else None
        if loc is None:
            raise _not_the_app(root, share_, e.code) from None
    except (urllib.error.URLError, OSError, TimeoutError):
        raise Refused(
            "The shared sheet can't be reached right now. Try again in a moment.", "offline"
        ) from None
    else:
        resp.close()
        raise Refused(
            "The shared sheet answered in a way orch does not know. Try again in a moment.", "refused"
        )
    cap = urllib.parse.urlsplit(urllib.parse.urljoin(share_["link"], loc))
    prefix = f"/a/{share_['app']}/~"
    segments = cap.path.split("/")
    if (
        (cap.scheme, cap.netloc) != (link.scheme, link.netloc)
        or not cap.path.startswith(prefix)
        or "%" in cap.path
        or "." in segments
        or ".." in segments
        or cap.path.count("/") != 4
    ):
        raise Refused("The shared sheet sent orch somewhere else. Nothing was sent.", "refused")
    base = urllib.parse.urlunsplit(
        (cap.scheme, cap.netloc, cap.path if cap.path.endswith("/") else cap.path + "/", "", "")
    )
    share_["cap"] = base
    _store_share(root, sid, share_)
    return base


def _not_the_app(root: Path, share_: dict, code: int) -> Refused:
    """A 401/403/404 that is not the app's own JSON answer: publish says that for an app it no longer has, but a
    sign-in or proxy page in between says it too. Only publish's own list decides it is gone (ORCH-3854)."""
    if code in (401, 403, 404) and _app_listed(root, share_["app"]) is not False:
        return Refused(
            f"The shared sheet did not answer itself (HTTP {code}): something in between (a sign-in page or a "
            "proxy) answered instead. Nothing was changed. Try again in a moment, or open the link in a browser "
            "to see what is in the way.",
            "offline",
        )
    return _gone(code)


def _gone(code: int) -> Refused:
    if code == 410:
        return Refused(
            "The link of this sheet has ended. Share it again: orch sheets share <sheet> --reset", "gone"
        )
    if code in (401, 403, 404):
        return Refused(
            "The shared sheet is not there any more. Stop sharing here: orch sheets unshare <sheet> "
            "--discard",
            "gone",
        )
    return Refused(f"The shared sheet did not answer (HTTP {code}). Try again in a moment.", "offline")


def _call(root: Path, sid: str, path: str, body: dict | None = None) -> tuple[bytes, dict]:
    """One call to the shared copy with the helper key; the answer body and its headers. Refused with the app's
    own words when it says no. A secret address that no longer works is looked up again once."""
    share_ = share_of(root, sid)
    if share_ is None:
        raise Refused(
            f"{sid} is not shared. Share it first (orch sheets share {sid}) or leave out --remote.",
            "not_shared",
        )
    for attempt in (0, 1):
        url = _cap(root, sid, share_, fresh=attempt == 1) + path
        headers = {"Authorization": "Bearer " + share_["keys"]["helper"], "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            url, data=data, headers=headers, method="POST" if body is not None else "GET"
        )
        try:
            with _open(req) as r:
                return r.read(MAX_DOWNLOAD + 1), dict(r.headers)
        except urllib.error.HTTPError as e:
            ctype = e.headers.get("Content-Type") or ""
            if "json" in ctype:  # the app itself answered
                try:
                    why = json.loads(e.read(65536)).get("error")
                except (ValueError, AttributeError):
                    why = None
                code = {409: "conflict", 403: "refused", 404: "not_found", 401: "gone"}.get(e.code, "refused")
                raise Refused(why or f"The shared sheet said no (HTTP {e.code}).", code) from None
            if attempt == 0 and e.code in (301, 302, 303, 307, 308, 401, 404):
                continue  # publish: the secret address changed (a reset elsewhere); look it up again
            raise _not_the_app(root, share_, e.code) from None
        except (urllib.error.URLError, OSError, TimeoutError):
            raise Refused(
                "The shared sheet can't be reached right now. Try again in a moment.", "offline"
            ) from None
    raise _gone(404)


def remote_file(root: Path, sid: str) -> tuple[bytes, int]:
    data, headers = _call(root, sid, "api/xlsx")
    if len(data) > MAX_DOWNLOAD:
        raise Refused("The shared sheet is larger than orch reads.", "too_large")
    rev = {k.lower(): v for k, v in headers.items()}.get("x-sheet-revision", "")
    if not rev.isdigit():
        raise Refused("The shared sheet did not say its revision. Try again in a moment.", "refused")
    return data, int(rev)


def remote_model(root: Path, sid: str):
    data, rev = remote_file(root, sid)
    return book.load_bytes(data, store._state(root)), rev


def remote_rev(root: Path, sid: str) -> int:
    data, _ = _call(root, sid, "api/state")
    return int(json.loads(data)["rev"])


def remote_set(
    root: Path, sid: str, tab: str | None, cells: dict[str, str], by: str, rev: int | None
) -> dict:
    if rev is None:
        rev = remote_rev(root, sid)
    data, _ = _call(root, sid, "api/set", {"tab": tab, "cells": cells, "rev": rev, "by": by})
    return json.loads(data)


# Formulas that reach outside the sheet when the file is opened in Excel or another program: links, web calls,
# other programs (DDE, `cmd|...`), add-in calls and other files ('[book.xlsx]Sheet1'!A1). R3.2: a partner on the
# link must never get one of these into the owner's own file (ORCH-3854). Any prefix counts (_xlfn., _xlws.,
# _xludf.), and so does any |, [ or \ outside quotes: a harmless formula made text is the safe mistake here.
_OUTSIDE = re.compile(
    r"(?<![A-Za-z0-9_])(?:HYPERLINK|WEBSERVICE|IMPORTDATA|IMPORTXML|IMPORTHTML|IMPORTFEED|"
    r"IMPORTRANGE|IMAGE|RTD|CALL|REGISTER|REGISTER\.ID|EXEC|DDE|DDEAUTO|INDIRECT)\s*\(",
    re.IGNORECASE,
)


def reaches_outside(text: object) -> bool:
    """True for a formula that can reach outside the sheet (see _OUTSIDE). Words in quotes do not count."""
    if not isinstance(text, str) or not text.startswith("="):
        return False
    bare = re.sub(r'"[^"]*"', '""', text)
    return bool(_OUTSIDE.search(bare)) or any(ch in bare for ch in "|[\\")


def _defuse(root: Path, remote: bytes, local: bytes) -> tuple[bytes, list[str]]:
    """The shared copy with every formula that reaches outside and was typed on the link (not the same as in the
    file here) made plain text: it shows what was typed and runs nothing. -> (bytes, the cells, 'Tab!A1')."""
    state = store._state(root)
    try:
        model = book.load_bytes(remote, state)
    except ValueError:
        raise Refused("The shared copy could not be read. Nothing was changed here.", "refused") from None
    try:
        mine = book.load_bytes(local, state)
    except ValueError:
        mine = None
    tabs = book.all_tabs(model)
    own = {name: i for i, name in enumerate(book.all_tabs(mine))} if mine is not None else {}
    made: list[str] = []
    for sheet, row, col in model.get_all_cells():
        text = model.get_cell_content(sheet, row, col)
        if not reaches_outside(text):
            continue
        j = own.get(tabs[sheet])
        if j is not None and mine.get_cell_content(j, row, col) == text:
            continue  # the owner's own formula, there before it was shared
        model.set_user_input(sheet, row, col, "'" + text)
        made.append(f"{tabs[sheet]}!{book.col_name(col)}{row}")
    if not made:
        return remote, []
    model.evaluate()
    return bytes(model.to_xlsx()), made


def _by(c: dict) -> str:
    """Who made a change on the link, as this workspace keeps it. The link's list is untrusted: control characters
    go, and anything that is neither link:<name> nor a valid author (names.valid_actor) becomes link:Someone."""
    by = c.get("by")
    by = re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", "", by).strip()[:80] if isinstance(by, str) else ""
    if by.startswith("link:"):
        return by if by[5:].strip() else "link:Someone"
    from . import names

    return by if by and names.valid_actor(by) else "link:Someone"


def _cell(c: dict) -> dict:
    """One cell of the link's list with only plain values: its ref, the old and new text (text or nothing)."""
    out = {"ref": c["ref"].upper()}
    for k in ("old", "new"):
        if k in c:
            out[k] = c[k] if isinstance(c[k], str) else None
    return out


def _is_ref(ref) -> bool:
    try:
        book.parse_ref(ref)
    except (ValueError, AttributeError, TypeError):
        return False
    return True


def _link_lines(sid: str, fresh: list[dict]) -> list[dict]:
    """The link's own change lines (one per cell, oldest first) as this workspace's change list keeps them: the
    cells one person wrote in one revision become one line (store.cell_entries)."""
    groups: dict[tuple, list[dict]] = {}
    for c in fresh:
        if _is_ref(c.get("ref")):
            tab = c.get("tab")
            tab = tab if isinstance(tab, int) and not isinstance(tab, bool) and 0 <= tab < 10_000 else None
            groups.setdefault((c["rev"], _by(c), tab), []).append(c)
    out: list[dict] = []
    for (rev, by, tab), items in groups.items():
        base = {"sheet": sid, "by": by, "rev": rev, **({"tab": tab} if tab is not None else {})}
        at = items[-1].get("at")
        if isinstance(at, int) and not isinstance(at, bool):
            base["at"] = at
        out += store.cell_entries(base, [_cell(c) for c in items])
    return out


def _link_changes(root: Path, sid: str) -> list:
    raw, _ = _call(root, sid, "api/changes")
    try:
        items = json.loads(raw).get("changes") or []
    except (ValueError, AttributeError):
        items = []
    return items if isinstance(items, list) else []


def _fresh(items: list, pulled: int) -> list[dict]:
    """The link's change lines newer than the last pull, oldest first (the link lists them newest first)."""
    return [
        c
        for c in reversed(items)
        if isinstance(c, dict) and isinstance(c.get("rev"), int) and c["rev"] > pulled
    ]


def _person(by: str) -> str:
    """How an author reads in the preview: the typed name of someone on the link, else a helper or you."""
    if by.startswith("link:"):
        return by[5:].strip()[:40] or "someone"
    if by.startswith("agent:") or by == "helper":
        return "a helper"
    return "you"


def _count(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def pull_preview(root: Path, sid: str) -> dict:
    """What `pull` would bring in, changing nothing here: the changes on the link since the last pull, by person
    (oldest first), how many are formulas, which formulas would be made plain text, and whether the file here was
    changed outside orch since (pull keeps a backup of it). `text` says it in one line: '3 changes from Anna,
    1 formula' (ORCH-3872)."""
    meta = store.get(root, sid)
    if meta is None:
        raise Refused(f"There is no sheet called {sid}.", "not_found")
    data, rev = remote_file(root, sid)
    if safety.parts(data):  # pull would refuse it: say so now, not after "Next: pull"
        raise Refused("The shared copy has parts orch cannot keep. Nothing was changed here.", "refused")
    items = _link_changes(root, sid)
    cur = store._registry(root).get(sid)
    cur = cur if isinstance(cur, dict) else {}
    pulled = int(cur.get("pulled_rev", cur.get("rev") or 0))
    fresh = [c for c in _fresh(items, pulled) if _is_ref(c.get("ref"))]
    people: dict[str, int] = {}
    for c in fresh:
        name = _person(_by(c))
        people[name] = people.get(name, 0) + 1
    formulas = sum(1 for c in fresh if isinstance(c.get("new"), str) and c["new"].startswith("="))
    path = store._inside(root, meta["path"])
    local = path.read_bytes() if path is not None else b""
    _, made_plain = _defuse(root, data, local)
    outside = bool(cur.get("fingerprint")) and safety.fingerprint(local) != cur.get("fingerprint")
    if fresh:
        parts = [
            (_count(n, "change") + " from " if i == 0 else f"{n} from ") + name
            for i, (name, n) in enumerate(people.items())
        ]
        text = ", ".join(parts) + (f", {_count(formulas, 'formula')}" if formulas else "")
    elif rev > pulled:
        text = f"The shared copy is at revision {rev}; no cell changes are listed for it"
    else:
        text = "Nothing new on the link since the last pull"
    return {
        "sheet": sid,
        "revision": rev,
        "since": pulled,
        "changes": len(fresh),
        "by": [{"name": name, "changes": n} for name, n in people.items()],
        "formulas": formulas,
        "made_plain": made_plain,
        "changed_here": outside,
        "text": text,
    }


def pull(root: Path, sid: str) -> dict:
    """The shared copy becomes the file here (a backup of the old one first) at the shared revision, and who
    changed what on the link comes into this workspace's change list."""
    meta = store.get(root, sid)
    if meta is None:
        raise Refused(f"There is no sheet called {sid}.", "not_found")
    data, rev = remote_file(root, sid)
    if safety.parts(data):
        raise Refused("The shared copy has parts orch cannot keep. Nothing was changed here.", "refused")
    items = _link_changes(root, sid)
    with store.writing(root):
        path = store._inside(root, meta["path"])
        if path is None:
            raise Refused(f"The file of {sid} is gone ({meta['path']}).", "gone")
        reg = store._registry(root, strict=True)
        cur = reg.get(sid) if isinstance(reg.get(sid), dict) else {"path": meta["path"]}
        local_rev = int(cur.get("rev") or 0)
        pulled = int(cur.get("pulled_rev", local_rev))
        local = path.read_bytes()
        data, made_plain = _defuse(root, data, local)
        backup = safety.backup(root, sid, local, store._state(root))
        book.write_bytes(data, path)
        cur.update(rev=rev, fingerprint=safety.fingerprint(data), pulled_rev=rev, backup=backup)
        reg[sid] = cur
        store._write_registry(root, reg)
        fresh = _fresh(items, pulled)
        store.record_many(  # one write for every line (ORCH-3849); one line per write on the link (ORCH-3872)
            root,
            _link_lines(sid, fresh)
            + (
                [
                    {
                        "sheet": sid,
                        "by": "agent:sheets",
                        "what": "safety",
                        "text": f"made {len(made_plain)} formula(s) typed on the link plain text, because they reach "
                        f"outside the sheet (links, web or other programs): {', '.join(made_plain[:20])}",
                        "rev": rev,
                    }
                ]
                if made_plain
                else []
            )
            + [
                {
                    "sheet": sid,
                    "by": "agent:sheets",
                    "what": "pull",
                    "text": f"brought the shared copy here (revision {rev})",
                    "rev": rev,
                }
            ],
        )
    out = {"sheet": sid, "revision": rev, "changes": len(fresh), "backup": backup}
    if made_plain:
        out["made_plain"] = made_plain
    return out
