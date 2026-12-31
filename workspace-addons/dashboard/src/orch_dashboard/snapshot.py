"""Static single-file snapshot: the same pages with the data embedded. No inbox (private messages stay local)."""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from .data import load_state
from .server import page_asset, web_file
from .views import ViewPuller


def _inline_json(obj) -> str:
    return json.dumps(obj).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _env_bin() -> str | None:
    """`$ORCH_BIN` as an orch_bin: this Python's own orch (SELF) where the launcher is not started (Windows)."""
    env = os.environ.get("ORCH_BIN")
    if not env:
        return None
    try:
        from orch import procs
    except ImportError:
        return env
    return procs.SELF if procs.orch_cmd(env) == procs.orch_python_argv() else env


# ORCH-5505: the pages of one long list a copy holds. Each page above 1 is one more `orch <name> view` run when the
# copy is made, and all of them sit in the one file; the page says so when the list has more.
MAX_COPY_PAGES = 20


def _later_pages(puller: ViewPuller, name: str, first: dict) -> dict[str, dict]:
    """Pages 2 to n of a list the add-on keeps in pages (list `page`), by page number. A copy makes no requests, so
    Next can only show what is in it. It ends at the cap or at the first page that does not come: never a hole."""
    blocks = (first.get("view") or {}).get("blocks") or []
    of = next((b["page"]["of"] for b in blocks if b.get("type") == "list" and b.get("page")), 1)
    pages: dict[str, dict] = {}
    for k in range(2, min(of, MAX_COPY_PAGES) + 1):
        got = puller.pull(name, k)
        at = [b["page"]["at"] for b in (got.get("view") or {}).get("blocks", []) if b.get("page")]
        if got["state"] != "ok" or at[:1] != [k]:  # the list got shorter meanwhile, or the page failed
            break
        pages[str(k)] = _shown(got)
    return pages


def _shown(pulled: dict) -> dict:
    """An own page or piece never opens in a copy (ORCH-4744), so its data, which nobody would see, stays here."""
    v = pulled.get("view")
    if not isinstance(v, dict):
        return pulled
    view = {k: x for k, x in v.items() if k not in ("data", "own_page")}
    view["blocks"] = [b for b in v["blocks"] if b["type"] != "own"]
    return {**pulled, "view": view}


def _mask_chat(state: dict) -> None:
    """A copy can leave this computer (publish): the Chat's previews, History lines and link cards stay masked
    there (ORCH-6743), wherever in the chat data they sit (the chats list and the days carry their own)."""
    try:
        from orch import phone_view
    except ImportError:
        return

    def walk(v) -> None:
        if isinstance(v, list):
            for x in v:
                walk(x)
            return
        if not isinstance(v, dict):
            return
        if v.get("kind") == "reference" and "url" in v:
            url = str(v.get("url") or "")
            v["url"] = phone_view.safe_url(url) or ""
            v["title"] = phone_view._clip(str(v.get("title") or url), 120)
        for key in ("preview", "last"):  # one-line cuts of a message
            if isinstance(v.get(key), str):
                v[key] = phone_view._clip(v[key], 120)
        for x in v.values():
            walk(x)

    walk(state.get("chat"))
    walk(state.get("ticket_chats"))


def render_snapshot(root: Path, with_addons: bool = False, orch_bin: str | None = None) -> str:
    """Return the snapshot as one HTML string (css, js, logo and data inline)."""
    orch_bin = orch_bin or _env_bin()
    state = load_state(root, orch_bin=orch_bin, with_addons=with_addons)
    _mask_chat(state)
    if with_addons:  # the user asked: add-on tabs go along, each with its pulled view
        puller = ViewPuller(root, orch_bin)
        state["views"] = {
            a["name"]: _shown(puller.pull(a["name"])) for a in state["addons"] if a["dashboard"]
        }
        later = {name: _later_pages(puller, name, first) for name, first in state["views"].items()}
        if any(later.values()):
            state["view_pages"] = {name: pages for name, pages in later.items() if pages}
    html = web_file("index.html").decode()
    logo = base64.b64encode(web_file("logo.svg")).decode()
    html = html.replace('src="logo.svg"', f'src="data:image/svg+xml;base64,{logo}"')
    icon = base64.b64encode(web_file("favicon.svg")).decode()
    html = html.replace('href="favicon.svg"', f'href="data:image/svg+xml;base64,{icon}"')
    html = html.replace('<link rel="apple-touch-icon" href="apple-touch-icon.png">\n', "")
    html = html.replace(
        '<link rel="manifest" href="manifest.webmanifest" crossorigin="use-credentials">\n', ""
    )  # a copy is no app to install
    html = re.sub(
        r'<link rel="stylesheet" href="([\w./-]+)">',
        lambda m: f"<style>{page_asset(m.group(1)).decode()}</style>",
        html,
    )
    data = f"<script>window.ORCH_SNAPSHOT={_inline_json(state)};</script>"
    html = html.replace('<script src="blocks.js">', data + '<script src="blocks.js">', 1)
    html = re.sub(
        r'<script src="([\w./-]+)"></script>',
        lambda m: f"<script>{page_asset(m.group(1)).decode()}</script>",
        html,
    )
    return html


def write_snapshot(root: Path, out: Path, with_addons: bool = False) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_snapshot(root, with_addons), encoding="utf-8")
    return out


def _app_name(root: Path) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", root.name.lower()).strip("-")[:30].strip("-")
    return f"dashboard-{slug}" if slug else "dashboard"


def write_app(root: Path, folder: Path, with_addons: bool = False) -> Path:
    """Write a deployable static app folder (index.html + app.toml, private) per contracts/app.toml.md."""
    write_snapshot(root, folder / "index.html", with_addons)
    (folder / "app.toml").write_text(
        f'name   = "{_app_name(root)}"\nabout  = "Read-only dashboard snapshot"\nstack  = "static"\n'
        'store  = "none"\npublic = false\n',
        encoding="utf-8",
    )
    return folder


def publish_snapshot(root: Path, run=subprocess.run, with_addons: bool = False) -> int:
    """Build the static app in a temp folder and call `orch publish app <folder> --private`.
    The orch CLI prints the private link."""
    with tempfile.TemporaryDirectory(prefix="orch-dash-") as d:
        write_app(root, Path(d), with_addons)
        try:
            return run(["orch", "publish", "app", d, "--private"]).returncode
        except FileNotFoundError:
            print("The orch command was not found. Install orch first.", file=sys.stderr)
            return 127
