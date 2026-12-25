"""The workspace look (icon + colour), its description and the workspace switcher.

Everything goes through the `orch` command: `orch look show|set|shared-pages|link-previews`, `orch status --json` (the workspaces
orch knows on this computer, with their look) and `orch <service> profile` (the description proposal, which the owner
approves in the service's admin page). The caller is always the signed-in session user: actions.py adds
`--by human:<user>`; no request field names a caller. The lines that name a service live here only.
"""

from __future__ import annotations

import hashlib
import re
import time
import unicodedata
from pathlib import Path

ID = re.compile(r"[a-z0-9-]{1,32}")
SERVICES = ("relay", "publish")  # the proposal goes to the first connected one only
MAX_DESCRIPTION = 280
_CACHE: dict[str, tuple[float, dict | None]] = {}
TTL = 10.0  # `orch look show` asks the services; the 3 s page poll must not


def _actions():
    from . import actions  # late: actions builds its op table from this file

    return actions


def _bad(msg):
    return _actions().BadRequest(msg)


def _pick(v, name):
    if v is None:
        return None
    if not isinstance(v, str) or not ID.fullmatch(v):
        raise _bad(f"That {name} is not available.")
    return v


def _look_set(a):
    """Pick the icon and colour: `orch look set --icon=<id>|none --color=<token>|auto` (the core checks the ids)."""
    _actions()._only(a, ("icon", "color"))
    icon, color = _pick(a.get("icon"), "icon"), _pick(a.get("color"), "colour")
    return ["look", "set"], [f"--icon={icon or 'none'}", f"--color={color or 'auto'}"], []


def _look_shared(a):
    """Show the workspace name and icon on shared file pages: `orch look shared-pages on|off`."""
    _actions()._only(a, ("on",))
    if not isinstance(a.get("on"), bool):
        raise _bad("Say on or off.")
    return ["look", "shared-pages", "on" if a["on"] else "off"], [], []


def _look_previews(a):
    """Show a preview of shared files in chats: `orch look link-previews on|off`."""
    _actions()._only(a, ("on",))
    if not isinstance(a.get("on"), bool):
        raise _bad("Say on or off.")
    return ["look", "link-previews", "on" if a["on"] else "off"], [], []


TAG = re.compile(r"[a-z0-9-]{1,24}")
MAX_TAGS = 4


def _line(t):
    if (
        not isinstance(t, str)
        or len(t.strip()) > MAX_DESCRIPTION
        or any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in t)
    ):
        raise _bad(f"Write one line of at most {MAX_DESCRIPTION} characters.")
    return t.strip()


def _look_profile(a):
    """Propose the description and/or tags: `orch <service> profile --description=... --tags=a,b`. It stays a
    proposal until the owner approves it in the service's admin page. The description itself is saved
    by `workspace.set`; this op only sends it on."""
    _actions()._only(a, ("service", "description", "tags"))
    if a.get("service") not in SERVICES:
        raise _bad("Connect this workspace first.")
    args = []
    if "description" in a:
        args.append(f"--description={_line(a['description'])}")
    if "tags" in a:
        tags = a["tags"]
        if (
            not isinstance(tags, list)
            or len(tags) > MAX_TAGS
            or not all(isinstance(t, str) and TAG.fullmatch(t) for t in tags)
        ):
            raise _bad(f"Use up to {MAX_TAGS} tags: lowercase letters, digits and hyphens.")
        args.append("--tags=" + ",".join(tags))
    if not args:
        raise _bad("Say what to send.")
    return [a["service"], "profile"], args, []


LOOK_OPS = {
    "look.set": _look_set,
    "look.shared": _look_shared,
    "look.previews": _look_previews,
    "look.profile": _look_profile,
}


def forget(root: Path) -> None:
    """After a look action: the next state reads the fresh values."""
    _CACHE.pop(str(root), None)


def _s(v, n):
    return v[:n] if isinstance(v, str) else None


def _tags(v):
    if not isinstance(v, list):
        return None
    return [t for t in v if isinstance(t, str) and TAG.fullmatch(t)][:MAX_TAGS]


MAX_WORKSPACES = 50
NEEDS_WORKERS = (
    4  # `orch counts` of the other workspaces side by side (ORCH-3709: one after another, 3 s each)
)


def home_needs(counts) -> int | None:
    """The number a workspace's Home shows ("2 things need you"), from its one count (orch/counts.py, ORCH-5469);
    None when it is not known."""
    home = counts.get("home") if isinstance(counts, dict) else None
    n = home.get("count") if isinstance(home, dict) else None
    return n if isinstance(n, int) else None


def _workspaces(root: Path, orch_bin: str | None) -> list[dict]:
    from .data import ThreadPoolExecutor, run_orch  # its jobs keep the caller's context

    rows = run_orch(orch_bin, ["status", "--json"], root)
    here = str(root.resolve())
    found = []
    for w in rows if isinstance(rows, list) else []:
        if len(found) >= MAX_WORKSPACES:  # the cap before any `orch counts` runs, not only on the result
            break
        if not (
            isinstance(w, dict) and isinstance(w.get("workspace"), str) and isinstance(w.get("name"), str)
        ):
            continue
        url = next(
            (
                a.get("url")
                for a in w.get("addons") or []
                if isinstance(a, dict) and a.get("addon") == "dashboard" and isinstance(a.get("url"), str)
            ),
            None,
        )
        if url and not re.fullmatch(r"http://(127\.0\.0\.1|localhost):[0-9]{1,5}(/[!-~]*)?", url[:200]):
            url = None
        found.append((w, url))

    def needs_of(item) -> int | None:
        w, url = item
        path = Path(w["workspace"])
        try:
            if (
                url
                and w["workspace"] != here  # this workspace: the state's own counts say it (ORCH-1621)
                and path.is_absolute()
                and path.is_dir()
                and (path / ".orch").is_dir()
            ):
                return home_needs(run_orch(orch_bin, ["counts", "--json"], path, timeout=3.0))
        except (OSError, ValueError):
            pass
        return None

    with ThreadPoolExecutor(max_workers=NEEDS_WORKERS) as pool:
        counts = list(pool.map(needs_of, found))
    out = []
    for (w, url), needs in zip(found, counts, strict=True):
        icon, color = w.get("icon"), w.get("color")
        out.append(
            {
                "name": w["name"][:60],
                "folder": Path(w["workspace"]).name[:60],  # E2E r12 #20: under the name in the switcher
                "needs": needs,
                "here": w["workspace"] == here,
                "url": url[:200] if url else None,
                "icon": icon if isinstance(icon, str) and ID.fullmatch(icon) else None,
                "color": color if isinstance(color, str) and ID.fullmatch(color) else None,
            }
        )
    return out


def place_id(root: Path) -> str | None:
    """This workspace's id for Saved places in the browser (ORCH-1273): a hash of the random local id, so the same
    workspace under two addresses is one saved row. The local id itself never reaches the page (consent is bound to
    it); None for a copy without one or an older core."""
    try:
        from orch.addons import read_local_id

        local = read_local_id(root)
    except (ImportError, OSError, ValueError):
        return None
    if not local:
        return None
    return "ws_" + hashlib.sha256(("orch-place:" + local).encode()).hexdigest()[:24]


def load_look(root: Path, orch_bin: str | None, fresh: bool = False) -> dict | None:
    """What Settings and the sidebar show about the look. None when `orch look` is not there (older core)."""
    from .data import run_orch

    key = str(root)
    hit = _CACHE.get(key)
    if hit and not fresh and time.monotonic() - hit[0] < TTL:
        return hit[1]
    show = run_orch(orch_bin, ["look", "show", "--json"], root, timeout=15.0)
    if not isinstance(show, dict) or "icon" not in show:
        _CACHE[key] = (time.monotonic(), None)
        return None
    shared = run_orch(orch_bin, ["look", "shared-pages", "--json"], root)
    previews = run_orch(orch_bin, ["look", "link-previews", "--json"], root)
    services = show.get("services") if isinstance(show.get("services"), dict) else {}
    service, description, pending = None, None, None
    relay_name, tags, pending_tags = None, [], None
    for name in SERVICES:
        if name in services and "error" not in (services[name] or {}):
            prof = run_orch(orch_bin, [name, "profile", "--json"], root, timeout=10.0)
            if isinstance(prof, dict):
                service = name
                description = _s(prof.get("description"), MAX_DESCRIPTION)
                p = prof.get("pending")
                pending = _s(p.get("description"), MAX_DESCRIPTION) if isinstance(p, dict) else None
                relay_name = _s(prof.get("name"), 60)
                tags = _tags(prof.get("tags")) or []
                pending_tags = _tags(p.get("tags")) if isinstance(p, dict) else None
                break
    out = {
        "icon": _s(show.get("icon"), 32),
        "color": _s(show.get("color"), 32),
        "set_by": show.get("set_by") if show.get("set_by") in ("agent", "human") else None,
        "shared_pages": shared.get("on")
        if isinstance(shared, dict) and isinstance(shared.get("on"), bool)
        else True,
        # None: this orch does not know chat previews yet (no switch is shown)
        "link_previews": previews.get("on")
        if isinstance(previews, dict) and isinstance(previews.get("on"), bool)
        else None,
        "service": service,
        "description": description,
        "pending": pending,
        "relay_name": relay_name,
        "tags": tags,
        "pending_tags": pending_tags,
        "waiting": pending is not None or pending_tags is not None,
        "workspaces": _workspaces(root, orch_bin),
        "place_id": place_id(root),
    }
    _CACHE[key] = (time.monotonic(), out)
    return out
