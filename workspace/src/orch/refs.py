"""Ticket references and shared display rules for the CLI, dashboard and phone.

Web references use active add-on kinds from [[ticket_links]], known-site labels,
then a plain Reference label. Other references identify tickets, artifacts or files.
"""

from __future__ import annotations

import json
import re
import stat
from functools import cache
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from orch.errors import Refused
from orch.text import clean_untrusted

KIND_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}(?::[a-z0-9][a-z0-9-]{0,31})?")
STATUS_RE = re.compile(r"[a-z0-9][a-z0-9 -]{0,23}")
MAX_URL = 2000


@cache
def known_sites() -> dict:
    return json.loads((Path(__file__).parent / "known_sites.json").read_text(encoding="utf-8"))


def _ascii_host(host: str) -> str:
    """A host as ASCII: punycode for a non-ASCII name, so a look-alike (a Cyrillic i) shows as xn--…."""
    if host.isascii():
        return host
    try:
        import idna  # UTS-46 when the package is there

        return idna.encode(host, uts46=True).decode("ascii")
    except ImportError:
        return host.encode("idna").decode("ascii")


def check_url(url) -> str:
    """An http(s) address with a host, one line, at most 2000 characters. Returns it in one canonical form
    (scheme://host[:port]/path?query#fragment, host lowercase ASCII) so every reader (core, dashboard, phone,
    browser) sees the same host. Refused: backslashes, whitespace, control and invisible characters, a user
    name or password before the host (`user@`), and hosts that do not encode."""
    u = url.strip() if isinstance(url, str) else ""
    bad = not u or len(u) > MAX_URL or "\\" in u
    bad = bad or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in u)
    bad = bad or clean_untrusted(u, MAX_URL) != u  # C1, bidi and invisible characters
    out = ""
    if not bad:
        try:
            p = urlsplit(u)
            host = p.hostname
            if p.scheme.lower() in ("http", "https") and host and "@" not in p.netloc:
                host = _ascii_host(host)
                netloc = f"[{host}]" if ":" in host else host
                if p.port is not None:
                    netloc += f":{p.port}"
                out = urlunsplit((p.scheme.lower(), netloc, p.path, p.query, p.fragment))
        except (ValueError, UnicodeError):
            out = ""
    if not out or len(out) > MAX_URL:
        raise Refused("A web reference must be a web address that starts with https:// or http://.")
    return out


def one_line(text, limit: int = 200) -> str:
    """Text shown on one line (a reference title, a status, an add-on's
    `say`): control characters (C0, DEL, C1, so no terminal escapes), bidi and invisible characters go, line
    breaks become spaces, cut to `limit`. Used on write and again when shown."""
    t = clean_untrusted(str(text), limit * 2)
    return " ".join(t.split())[:limit]


def short_url(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", url, flags=re.I).rstrip("/")


def _host_path(url: str) -> tuple[str, str]:
    try:
        p = urlsplit(url)
        host = (p.hostname or "").lower()
    except ValueError:
        return "", ""
    return host.removeprefix("www."), p.path or "/"


def site(url: str) -> dict | None:
    """The known site of an address: {name, icon, mono}, or None. First match in the table wins.
    A match is a host (`github.com`, any subdomain with `*.`) and optionally a path start (`/wiki`)."""
    host, path = _host_path(url)
    if not host:
        return None
    for h in known_sites()["hosts"]:
        for m in h["match"].split(", "):
            mhost, _, mpath = m.partition("/")
            if mhost.startswith("*."):
                ok = host.endswith(mhost[1:])
            else:  # subdomains count too (gist.github.com is GitHub); look-alikes never do
                ok = host == mhost or host.endswith("." + mhost)
            if ok and (not mpath or path == "/" + mpath or path.startswith("/" + mpath + "/")):
                return {"name": h["name"], "icon": h["icon"], "mono": h["mono"]}
    return None


def _pattern(p: str) -> re.Pattern:
    """`https://github.com/*/*/pull/*`: a `*` is one part of the address (no `/`, `?`, `#`); a `*` at the end
    also takes the rest of the address."""
    out = ""
    for i, part in enumerate(p.split("*")):
        if i:
            out += ".+" if i == p.count("*") and part == "" else r"[^/?#]+"
        out += re.escape(part)
    return re.compile(out, re.I)


def kinds_of(manifests: dict) -> list[dict]:
    """The reference types of the given add-on manifests (name -> manifest), by name; first wins a kind."""
    seen, out = set(), []
    for name, m in sorted(manifests.items()):
        for k in m.get("ticket_links") or []:
            if k["kind"] in seen:
                continue
            seen.add(k["kind"])
            out.append({**k, "addon": name})
    return out


def active_kinds(root: Path) -> list[dict]:
    from orch import addons

    return kinds_of(addons.active_manifests(root))


def kind_for(url: str, kinds: list[dict]) -> str:
    """The first add-on reference type whose pattern matches the address, else `url`."""
    for k in kinds:
        for p in k["match"]:
            if _pattern(p).fullmatch(url):
                return k["kind"]
    return "url"


def kind_of(link: dict) -> str:
    return link.get("kind", "url")


def _not_a_site_icon(icon: str) -> str:
    """An add-on link type on an address that is no known site never shows a site's icon (a `github` icon on
    evil.example would vouch for it): the generic link icon instead."""
    return "link" if icon in {h["icon"] for h in known_sites()["hosts"]} else icon


def describe(link: dict, kinds: list[dict], root: Path | None = None) -> dict:
    """How a reference is shown: label, short label (the type
    name, for lists), icon key and monogram, title (stored, else the short address), status (the stored word,
    for every web reference; readers show it with a capital first letter), group (Artifacts tab: the add-on
    label, else "References") and preview."""
    if not valid_reference(link, root):
        return dict(
            kind="invalid",
            host="",
            title="invalid reference",
            short="invalid reference",
            status=None,
            preview=None,
            addon=None,
            label="Reference",
            type="Reference",
            icon="link",
            mono=None,
            group="References",
        )
    if link.get("kind") in ("ticket", "artifact", "file"):
        label = link["kind"].capitalize()
        value = one_line(target(link), 300)
        if root is not None and link["kind"] in ("ticket", "artifact"):
            from orch import tickets

            try:
                other = tickets.load(root, link["ticket"])
                value = (
                    f"{other.get('key') or other['id']}: {one_line(other['title'])} "
                    f"({tickets.STATUS_WORDS[other['status']]})"
                )
                if link["kind"] == "artifact":
                    value += f" / {link['name']}"
            except (Refused, OSError, ValueError, KeyError):
                pass
        return dict(
            kind=link["kind"],
            host="",
            title=one_line(value, 300),
            short=one_line(value, 300),
            status=None,
            preview=None,
            addon=None,
            label=label,
            type=label,
            icon=link["kind"],
            mono=None,
            group="References",
        )
    url = link.get("url") if isinstance(link.get("url"), str) else ""
    title = one_line(link["title"]) if isinstance(link.get("title"), str) else ""
    k = next((x for x in kinds if x["kind"] == kind_of(link)), None)
    s = site(url)
    st = link.get("status")
    shown = st if isinstance(st, str) and STATUS_RE.fullmatch(st) else None
    out = {
        "kind": kind_of(link),
        "host": _host_path(url)[0],  # the real host, always shown next to the type
        "title": title or one_line(short_url(url), 300) or "Reference",
        "short": one_line(short_url(url), 300),
        "status": shown,  # the stored lower-case word, for every web reference
        "preview": None,
        "addon": None,
    }
    if k:
        out.update(
            label=f"{s['name']} · {k['label']}" if s else k["label"],
            type=k["label"],
            icon=s["icon"] if s else _not_a_site_icon(k["icon"]),
            mono=s["mono"] if s else k["label"][:2],
            group=k["label"],
            preview=k.get("preview"),
            addon=k["addon"],
        )
    elif s:
        out.update(label=s["name"], type=s["name"], icon=s["icon"], mono=s["mono"], group="References")
    else:
        out.update(label="Reference", type="Reference", icon="link", mono=None, group="References")
    return out


def ref_name(link: dict, root: Path | None = None) -> str:
    """A short name for history lines: the site and the item's own key (`GitHub #812`, `Jira BILL-207`),
    else the site (or "Reference") and the short address."""
    d = describe(link, [], root)
    m = re.search(r"/(?:issues|pull|pulls|merge_requests)/([0-9]+)", _host_path(link.get("url") or "")[1])
    m2 = re.search(r"/browse/([A-Za-z][A-Za-z0-9]*-[0-9]+)", _host_path(link.get("url") or "")[1])
    key = f"#{m[1]}" if m else m2[1] if m2 else one_line(d["short"], 60)
    return f"{d['label']} {key}"


def numbered(ticket: dict) -> list[tuple[int, dict]]:
    """References in the order shown to people."""
    return list(enumerate(ticket.get("refs") or [], 1))


def target(ref: dict) -> str:
    if ref["kind"] == "ticket":
        return ref["ticket"]
    if ref["kind"] == "artifact":
        return f"artifact:{ref['ticket']}/{ref['name']}"
    if ref["kind"] == "file":
        return ref["path"] + (f":{ref['line']}" if "line" in ref else "")
    return ref["url"]


def detect(root: Path, tid: str, value: str, kind=None, title=None, kinds=(), *, check_exists=True) -> dict:
    import os
    import posixpath
    from pathlib import PureWindowsPath

    from orch import safefile, tickets

    if not value or "\0" in value:
        raise Refused("Give a reference without empty or hidden characters.")
    if re.match(r"https?://", value, re.I):
        url = check_url(value)
        kind = kind or kind_for(url, list(kinds))
        if not KIND_RE.fullmatch(kind) or kind in ("ticket", "artifact", "file"):
            raise Refused("Give a web reference kind, such as url or github:pr.")
        out = dict(kind=kind, url=url)
        if title:
            if len(title) > 200:
                raise Refused("A reference title is at most 200 characters.")
            out["title"] = one_line(title)
        return out
    if kind or title:
        raise Refused("Kind and title are only used for web references.")
    if re.fullmatch(r"(?:t_[a-z0-9]+|[a-z0-9]{2,4}-[1-9][0-9]*)", value, re.I):
        other = tickets.load(root, tickets.resolve(root, value.lower()))["id"]
        if other == tid:
            raise Refused("A ticket cannot refer to itself.")
        return dict(kind="ticket", ticket=other)
    if value.startswith("artifact:"):
        name = value[len("artifact:") :]
        owner = tid
        first, sep, rest = name.partition("/")
        if sep and re.fullmatch(r"(?:t_[a-z0-9]+|[a-z0-9]{2,4}-[1-9][0-9]*)", first, re.I):
            owner = tickets.load(root, tickets.resolve(root, first.lower()))["id"]
            name = rest
        if not check_exists:
            if safefile._parts(name) is None:
                raise Refused("Give an artifact name inside its ticket folder.")
            return dict(kind="artifact", ticket=owner, name=name)
        try:
            data = safefile.read_ticket_file(root, owner, "artifacts", name, 0)
        except safefile.TooLarge:
            data = b""
        if data is None:
            raise Refused("That artifact does not exist as a regular file.")
        return dict(kind="artifact", ticket=owner, name=name)
    # "javascript:alert(1)", "mailto:x" or "ftp://x" are web-style addresses this field does not take
    # (ORCH-236); a one-letter drive ("C:/x") and a file line ("notes.md:12") are still files.
    if "://" in value or re.match(r"[a-z][a-z0-9+.-]+:(?![0-9]+$)", value, re.I):
        raise Refused("A web reference starts with https:// or http://.")
    value = value.replace("\\", "/")
    line = None
    match = re.fullmatch(r"(.+):([0-9]+)", value)
    if match:
        value, line = match[1], int(match[2])
        if line < 1:
            raise Refused("A file line starts at 1.")
    absolute = Path(value).is_absolute() or bool(PureWindowsPath(value).drive)
    path = posixpath.normpath(value)
    local = absolute or path == ".." or path.startswith("../")
    if not local and not Path(os.path.realpath(root / path)).is_relative_to(root.resolve()):
        raise Refused("That project path points outside the project.")
    if (not local and not safefile.file_ref_ok(root, path)) or any(
        p.rstrip(". ").lower() in (".orch", ".git") for p in path.split("/")
    ):
        raise Refused("Choose a project file outside .orch and .git.")
    full = Path(value) if absolute else (root / path)
    if check_exists and not full.exists():
        raise Refused("That is not a web address, a ticket or a file in this folder. Check it and try again.")
    out = dict(kind="file", path=str((root / path).absolute()) if local and not absolute else path)
    if line is not None:
        out["line"] = line
    if local:
        out["local"] = True
    return out


def valid_reference(ref, root: Path | None = None) -> bool:
    """Check stored targets before using them, with the same path rules as new references."""
    from orch import safefile

    if not isinstance(ref, dict):
        return False
    kind = ref.get("kind")
    if kind in ("ticket", "artifact"):
        tid = ref.get("ticket")
        if not isinstance(tid, str) or not safefile._ID_RE.fullmatch(tid):
            return False
        return kind == "ticket" or safefile._parts(ref.get("name")) is not None
    if kind == "file":
        path = ref.get("path")
        if not isinstance(path, str) or not path:
            return False
        if "line" in ref and (type(ref["line"]) is not int or ref["line"] < 1):
            return False
        try:
            checked = detect(root or Path.cwd(), "", path, check_exists=False)
            return (
                checked["kind"] == "file"
                and checked["path"] == path
                and bool(checked.get("local")) == bool(ref.get("local"))
            )
        except (Refused, OSError, ValueError, KeyError):
            return False
    return isinstance(kind, str) and isinstance(ref.get("url"), str)


def local_path(root: Path, tid: str) -> Path:
    from orch import safefile

    if not isinstance(tid, str) or not safefile._ID_RE.fullmatch(tid):
        raise Refused("That is not a ticket id. See your tickets with: orch ticket list")
    return root / ".orch" / "local" / "refs" / f"{tid}.json"


def local_refs(root: Path, tid: str) -> list[dict]:
    try:
        path = local_path(root, tid)
        if not stat.S_ISREG(path.lstat().st_mode):
            return []
        values = json.loads(path.read_text(encoding="utf-8-sig"))  # written as UTF-8 (Windows: not cp1252)
        return [ref for ref in values if valid_reference(ref, root)] if isinstance(values, list) else []
    except (Refused, OSError, ValueError):
        return []


def local_refs_to_write(root: Path, tid: str) -> list[dict]:
    """local_refs for a writer: refused when the file is there but cannot be read or holds no list, so a
    change never writes one entry over all the private references (ORCH-3978)."""
    path = local_path(root, tid)
    name = f".orch/local/refs/{tid}.json"
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise Refused(f"The private references file {name} must be a real file.")
        values = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return []
    except OSError:
        raise Refused(f"The private references file {name} can't be read right now. Try again.") from None
    except ValueError:
        values = None
    if not isinstance(values, list):
        raise Refused(
            f"The private references file {name} is broken (not a valid list): fix it by hand, or delete it"
            " to drop its references."
        )
    return [ref for ref in values if valid_reference(ref, root)]


def write_local(root: Path, tid: str, values: list[dict]) -> None:
    from orch import harness, net

    path = local_path(root, tid)
    for folder in (root / ".orch", path.parent.parent, path.parent):
        if folder.is_symlink():
            raise Refused("The local references folder must be a real folder.")
    harness.protect_local(root)  # .orch/local/ stays out of git; the team's .gitignore is never edited
    net.write_json(path, values, private=True)


def all_refs(root: Path, ticket: dict) -> list[tuple[int, dict]]:
    return [
        (n, ref)
        for n, ref in numbered({"refs": ticket["refs"] + local_refs(root, ticket["id"])})
        if valid_reference(ref, root)
    ]


def open_file_ref(root: Path, path: str, max_bytes: int) -> bytes | None:
    from orch.safefile import open_file_ref as read

    return read(root, path, max_bytes)
