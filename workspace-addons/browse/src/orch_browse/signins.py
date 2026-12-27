"""The sites the workspace's browser is signed in to (ORCH-4537).

Nothing says "signed in", so a site counts when a page of it was opened here (the door writes those down, never a
tracker inside another page) and the browser keeps a cookie of it that pages cannot read (HttpOnly), as a sign-in does.
A site means a whole site: forgetting example.com forgets www.example.com and login.example.com too.

While the browser runs its cookies are asked over the door; while it is closed they are read from its cookie file.
Standard library only: the dashboard reads through this module too.
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import shutil
import sqlite3
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from . import paths

VISITED = "visited.json"
MAX_VISITED = 10_000  # far past what a person signs in to: a dropped site would leave the list
MAX_LISTED = 500
# endings under which every name is a site of its own, beyond the two-part country ones (co.uk, com.au, ...)
SHARED_ENDINGS = frozenset(
    (
        "github.io",
        "gitlab.io",
        "pages.dev",
        "workers.dev",
        "web.app",
        "firebaseapp.com",
        "herokuapp.com",
        "netlify.app",
        "vercel.app",
        "azurewebsites.net",
        "cloudfront.net",
        "appspot.com",
        "blogspot.com",
        "myshopify.com",
    )
)
COUNTRY_SECOND = frozenset(("co", "com", "net", "org", "ac", "gov", "edu", "ne", "or", "gob"))


def site_of(host: str) -> str:
    """login.example.com -> example.com. An address or a single name stays as it is."""
    host = str(host or "").strip().strip(".").lower()
    with contextlib.suppress(ValueError):
        return str(ipaddress.ip_address(host.strip("[]")))
    parts = host.split(".")
    n = 2
    if len(parts) > 2 and (
        ".".join(parts[-2:]) in SHARED_ENDINGS or (len(parts[-1]) == 2 and parts[-2] in COUNTRY_SECOND)
    ):
        n = 3
    return ".".join(parts[-n:])


def origin(url: str) -> str:
    """scheme://host[:port] of a web page, else ""."""
    try:
        u = urlsplit(str(url))
        port = u.port
    except ValueError:
        return ""
    if u.scheme not in ("http", "https") or not u.hostname:
        return ""
    host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    return f"{u.scheme}://{host}" + (f":{port}" if port else "")


def visited(folder: Path) -> list[str]:
    """The origins of the pages opened in this browser, oldest first."""
    try:
        doc = json.loads((folder / VISITED).read_text(encoding="utf-8"))
        return [o for o in doc["origins"] if isinstance(o, str)]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def write_visited(folder: Path, origins: list[str]) -> None:
    paths._replace_text(folder / VISITED, json.dumps({"origins": origins[-MAX_VISITED:]}))


def sites(cookies: list[tuple[str, bool]], origins: list[str]) -> list[str]:
    """cookies: (domain, HttpOnly). The sites signed in to, by name."""
    opened = {site_of(urlsplit(o).hostname or "") for o in origins}
    kept = {site_of(domain) for domain, http_only in cookies if http_only}
    return sorted((opened & kept) - {""})[:MAX_LISTED]


def _file_cookies(folder: Path) -> list[tuple[str, bool]]:
    """(domain, HttpOnly) from the browser's cookie file, read from a copy: the browser may hold the file. Values
    are never read."""
    default = folder / "profile" / "Default"
    source = next((p for p in (default / "Network" / "Cookies", default / "Cookies") if p.is_file()), None)
    if source is None:
        return []
    with tempfile.TemporaryDirectory(dir=folder) as tmp:  # in the browser's own private folder
        copy = Path(tmp) / "Cookies"
        for end in ("", "-journal", "-wal"):
            with contextlib.suppress(FileNotFoundError):
                shutil.copyfile(f"{source}{end}", f"{copy}{end}")
        db = sqlite3.connect(copy)
        try:
            rows = db.execute("SELECT host_key, is_httponly FROM cookies").fetchall()
        finally:
            db.close()
    return [(str(h), bool(o)) for h, o in rows]


def from_file(folder: Path) -> list[str]:
    """The list while the browser is closed. Raises OSError or sqlite3.Error when the file cannot be read."""
    return sites(_file_cookies(folder), visited(folder))
