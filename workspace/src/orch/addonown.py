"""A workspace's own add-ons (ORCH-4321, Marketplace C): the light kind.

An own add-on lives in the workspace, `.orch/own-addons/<name>/`, so the team gets it with the workspace's
git: `orch-addon.toml` (the normal orch.addon/1 manifest, `run = "main"`), ONE Python file `main.py`
(standard library only, no packages) and its skill. It is turned on per computer with one yes of a PERSON (a
helper is refused): the folder is copied into the guarded orch home (addonsnap) and that copy, the exact
bytes the person said yes to, is what runs, with orch's own Python and the cleaned environment of an outside
add-on. When the folder in the workspace changes (a teammate's commit, a helper's edit) the add-on is off
here until someone gives a new yes, and the card for that yes shows what changed and who changed it.

Never runs add-on code to read, list or show a card. `try_run` runs the LIVE folder once for the helper who
writes it and turns nothing on.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from orch import addons, addonsnap, addontemplates, safegit
from orch.errors import Refused

RUN = "main"
RUN_FILE = "main.py"
REL = ".orch/own-addons"
# keys the light kind does not take in v1: no background process, no own page, no check on helper starts, no
# collector, no merge queue, nothing that runs at turn-on or turn-off
NOT_LIGHT = {
    "event_formats": "a collector",
    "merge_queue": "the merge queue",
    "page": "its own page server",
    "setup": "a setup command",
    "api-credits": "API credits",
    "replaces": "the place of an add-on that left orch",
}
NOT_LIGHT_TRUE = {
    "background": "a background process",
    "runs_agents": "starting helpers",
    "needs": "Home rows",
    "leave": "a leave command",
    "before_start": "a check before helper starts",
    "starts_waiting": "starting waiting tickets",
    "ticket_text": "text for a run's start",
}
TRY_TIMEOUT = 30
DIFF_MAX_LINES = 120
TEXT_EXT = {".py", ".toml", ".md", ".txt", ".json", ".html"}
# control characters (a terminal escape could redraw the card) and bidi overrides (text that reads in another
# order than it runs) never reach the card: each shows as a visible mark
_HIDDEN = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]")


def plain(text: str) -> str:
    return _HIDDEN.sub(lambda m: f"<U+{ord(m.group()):04X}>", text)


def _name(rel: str) -> str:
    """A file's name on the card: one line, so a name cannot write a line of its own there."""
    return _cut(plain(rel).replace("\n", "<U+000A>").replace("\t", "<U+0009>"))


LINE_MAX = 300
_CUT_MARK = " (line cut: read the whole line in the folder)"


def _cut(line: str) -> str:
    """A long line never hides code: it is cut where everyone sees it was cut."""
    return (
        line
        if len(line) <= LINE_MAX
        else line[:LINE_MAX] + f" … {len(line) - LINE_MAX} more characters" + _CUT_MARK
    )


def _first(rel: str) -> tuple[int, str]:
    """main.py, the manifest and own pages first in a change: the diff's cap never cuts code that runs."""
    return (0 if rel in (RUN_FILE, addons.MANIFEST) else 1 if PAGE_FILE.fullmatch(rel) else 2, rel)


def top(root: Path) -> Path:
    return Path(root) / ".orch" / "own-addons"


def folder(root: Path, name: str) -> Path:
    if not addons.NAME_RE.match(name):
        raise Refused(f"'{name}' is not an add-on name.")
    return top(root) / name


def names(root: Path) -> list[str]:
    """The add-on folders in this workspace (a plain folder named like an add-on, holding a manifest)."""
    t = top(root)
    if not t.is_dir() or t.is_symlink():
        return []
    out = []
    for p in sorted(t.iterdir()):
        if (
            addons.NAME_RE.match(p.name)
            and p.is_dir()
            and not p.is_symlink()
            and (p / addons.MANIFEST).is_file()
        ):
            out.append(p.name)
    return out


def is_own(root: Path, name: str) -> bool:
    return addons.NAME_RE.match(name) is not None and name in names(root)


def check_light(m: dict, name: str, base: Path, *, words: bool = True) -> None:
    """The light kind's own rules on top of parse_manifest. words=False: the template's words may still be
    there (a try of the fresh template)."""
    if m["name"] != name:
        raise Refused(
            f"The folder is called {name} but its {addons.MANIFEST} says "
            f'name = "{m["name"]}": make them the same.'
        )
    if m["run"] != RUN:
        raise Refused(f'An add-on made here says run = "{RUN}" (its code is {RUN_FILE}).')
    p = base / RUN_FILE
    if not p.is_file() or p.is_symlink():
        raise Refused(f"An add-on made here needs its code in {RUN_FILE} next to {addons.MANIFEST}.")
    if (base / "pyproject.toml").exists():
        raise Refused(
            "An add-on made here has no pyproject.toml: it is one Python file, run by orch's own Python."
        )
    for k, what in NOT_LIGHT.items():
        if k in m:
            raise Refused(
                f"An add-on made here cannot have {what} ({k}). Make it a full add-on in a git repo for that."
            )
    left = [
        k
        for k, v in (("description", m["description"]), *(m.get("about") or {}).items())
        if _template_words(v)
    ]
    if words and left:
        raise Refused(f"Write its own words in {', '.join(left)}: it still has the template's.")
    for k, what in NOT_LIGHT_TRUE.items():
        if m.get(k) is True:
            raise Refused(
                f"An add-on made here cannot have {what} ({k}). Make it a full add-on in a git repo for that."
            )


TEMPLATE_WORDS = ("say in one sentence", "Say what helpers")


def _template_words(v: object) -> bool:
    return isinstance(v, str) and any(w.lower() in v.lower() for w in TEMPLATE_WORDS)


def read_folder(root: Path, name: str, *, words: bool = True) -> tuple[dict, dict[str, bytes], str]:
    """(manifest, files, content hash) of the live folder. Refused when it is not a valid light add-on."""
    base = folder(root, name)
    if not (base / addons.MANIFEST).is_file():
        raise Refused(f"There is no add-on {name} made in this workspace ({REL}/{name}).")
    files = addonsnap.read_tree(base)  # a link or a special file anywhere is refused here
    try:
        m = addons.parse_manifest(base / addons.MANIFEST)
    except Refused as e:
        raise Refused(f"{name}: {e}".replace("Refused: ", "")) from None
    check_light(m, name, base, words=words)
    return m, files, addonsnap.tree_hash(files)


# ---------------------------------------------------------------- who changed it


def _git(root: Path, *args: str) -> str | None:
    rc, out, _ = safegit.run(list(args), root, 10, read_only=True, strip=False, root=root)
    return out if rc == 0 else None


def made_by(root: Path, name: str) -> dict:
    """Who made or last changed the folder, from the workspace's git: {by, commit, when, subject, saved}.
    saved=False: the folder has changes that are not in a commit yet (made on this computer)."""
    rel = f"{REL}/{name}"
    out: dict = {"by": "", "commit": "", "when": "", "subject": "", "saved": False, "git": False}
    log = _git(root, "log", "-1", "--format=%an%x1f%h%x1f%cs%x1f%s", "--", rel)
    if log is None:
        return out
    out["git"] = True
    parts = log.strip().split("\x1f")
    if len(parts) == 4:
        out.update(
            by=plain(parts[0])[:80], commit=parts[1][:12], when=parts[2][:10], subject=plain(parts[3])[:120]
        )
    st = _git(root, "status", "--porcelain", "--untracked-files=all", "--", rel)
    out["saved"] = bool(out["commit"]) and st is not None and not st.strip()
    return out


def made_by_text(w: dict) -> str:
    if not w.get("git"):
        return "Made in this workspace (no git here, so orch cannot say by whom)."
    if not w.get("commit"):
        return "Made in this workspace on this computer; not saved in git yet."
    line = f"Last changed by {w['by']} in commit {w['commit']} ({w['when']}): {w['subject']}"
    return line if w.get("saved") else line + ". Changed again on this computer since; not saved in git yet."


# ---------------------------------------------------------------- the card


def _adds(m: dict, files: dict[str, bytes] | None = None) -> list[str]:
    out = [f"A command for you and helpers: orch {m['name']}"]
    if m.get("dashboard"):
        out.append(f"A page in the dashboard: {m['dashboard']['label']}")
    own = sorted(f for f in files or {} if PAGE_FILE.fullmatch(f))
    if own:
        out.append(f"Its own design for that page ({', '.join(own)}); it cannot reach the internet")
    for c in m.get("home_card") or []:
        out.append(f"A card on Home: {c['title']}")
    for p in m.get("ticket_panel") or []:
        out.append(f"A panel on the ticket page: {p['title']}")
    if "ticket_ext" in m or m.get("ticket_fields"):
        out.append(f"Data on tickets under ext.{m['name']}")
    return out


def _unread(data: bytes) -> str:
    """A file the card cannot show. The mark is of its content: a change of the same size is seen too."""
    mark = hashlib.sha256(data).hexdigest()[:12]
    return f"(not shown here, read it in the folder: {len(data)} bytes, content {mark})"


def _text_files(files: dict[str, bytes]) -> dict[str, list[str]]:
    out = {}
    for rel, data in files.items():
        if Path(rel).suffix in TEXT_EXT:
            try:
                out[rel] = data.decode("utf-8").split("\n")  # only real lines: other breaks show as a mark
            except UnicodeDecodeError:
                out[rel] = [_unread(data)]
        else:
            out[rel] = [_unread(data)]
    return out


def changes(old: dict[str, bytes], new: dict[str, bytes], old_m: dict | None, new_m: dict) -> dict:
    """What changed between the copy a person said yes to and the folder now: files, a short diff, new
    permissions, whether the helper instructions changed."""
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    changed = sorted((k for k in set(old) & set(new) if old[k] != new[k]), key=_first)
    a, b = _text_files(old), _text_files(new)
    diff: list[str] = []
    part: list[str] = []  # files the cap keeps from being shown in full: named, never silent
    for rel in [*sorted([*changed, *added], key=_first), *removed]:
        lines = difflib.unified_diff(
            a.get(rel, []), b.get(rel, []), f"a/{_name(rel)}", f"b/{_name(rel)}", lineterm="", n=2
        )
        new_lines = [_cut(plain(ln)) for ln in lines] or [f"{_name(rel)}: {_unread(new.get(rel, b''))}"]
        if len(diff) + len(new_lines) > DIFF_MAX_LINES:
            part.append(rel)
        diff += new_lines
    cut = len(diff) > DIFF_MAX_LINES or any(ln.endswith(_CUT_MARK) for ln in diff)
    diff = diff[:DIFF_MAX_LINES] + [
        f"(not shown in full, read it in the folder: {_name(rel)})" for rel in part
    ]
    perms_old = (old_m or {}).get("permissions") or {}
    perms_new = new_m.get("permissions") or {}
    new_perms = {
        k: [x for x in perms_new.get(k, []) if x not in perms_old.get(k, [])]
        for k in addons.PERMISSION_KINDS
        if [x for x in perms_new.get(k, []) if x not in perms_old.get(k, [])]
    }
    from orch import addongit

    helper_changed = old_m is not None and addongit._helper_text(old_m) != addongit._helper_text(new_m)
    return {
        "added": [_name(x) for x in added],
        "removed": [_name(x) for x in removed],
        "changed": [_name(x) for x in changed],
        "diff": diff,
        "diff_cut": cut,
        "new_permissions": new_perms,
        "helper_text_changed": helper_changed,
    }


def _entry(name: str) -> dict | None:
    return next((e for e in addons.registry(ships_check=False) if e["name"] == name), None)


def _own_entry(root: Path, name: str) -> dict | None:
    """This computer's entry for the own add-on `name` of THIS workspace."""
    e = _entry(name)
    if e is None or not isinstance(e.get("own"), dict):
        return None
    return e if _same_ws(e["own"].get("workspace"), root) else None


def _same_ws(a: object, root: Path) -> bool:
    return isinstance(a, str) and os.path.normcase(os.path.realpath(a)) == os.path.normcase(
        os.path.realpath(root)
    )


def state(root: Path, name: str) -> str:
    """on | new (never turned on here) | changed (the folder differs from the yes) | off (turned off here)."""
    e = _own_entry(root, name)
    if e is None:
        return "new"
    try:
        _m, _files, h = read_folder(root, name)
    except Refused:
        return "changed"
    if h != e.get("hash"):
        return "changed"
    return "on" if name in addons.active(root) else "off"


def card(root: Path, name: str) -> dict:
    """The card a person reads before the yes (never runs add-on code)."""
    m, files, h = read_folder(root, name)
    from orch import addongit

    e = _own_entry(root, name)
    st = state(root, name)
    c = {
        "name": name,
        "title": (m.get("dashboard") or {}).get("label") or name.replace("-", " ").capitalize(),
        "version": m["version"],
        "description": m["description"],
        "folder": f"{REL}/{name}",
        "hash": h,
        "short": h[:12],
        "state": st,
        "made": made_by(root, name),
        "adds": _adds(m, files),
        "permissions": {k: list((m.get("permissions") or {}).get(k, [])) for k in addons.PERMISSION_KINDS},
        "helper_text": addongit._helper_text(m),
        "commands": _commands(files),
        "problem": clash(root, name),
    }
    if e is not None and e.get("hash") != h:
        old = _snapshot_files(e)
        old_m = None
        if old is not None:
            try:
                old_m = addons.parse_manifest(Path(e["source"]) / addons.MANIFEST)
            except Refused:
                old_m = None
        c["changes"] = changes(old or {}, files, old_m, m)
    return c


def _commands(files: dict[str, bytes]) -> list[str]:
    """The subcommands main.py names in its COMMANDS tuple (the template's convention; read, never run)."""
    src = files.get(RUN_FILE, b"").decode("utf-8", "replace")
    hit = re.search(r"^COMMANDS\s*=\s*[({]([^)}]*)[)}]", src, re.M)
    if not hit:
        return []
    return [w for w in re.findall(r"['\"]([a-z][a-z0-9-]{0,20})['\"]", hit.group(1))][:12]


def _snapshot_files(e: dict) -> dict[str, bytes] | None:
    try:
        return addonsnap.read_tree(Path(e["source"]))
    except (Refused, OSError, KeyError):
        return None


def card_text(c: dict) -> str:
    lines = [
        f"{c['title']} {c['version']}: {c['description']}",
        "Made in this workspace (" + c["folder"] + "), not checked by orch.",
    ]
    lines.append(made_by_text(c["made"]))
    if c.get("problem"):
        lines.append("It cannot be turned on here: " + c["problem"])
    ch = c.get("changes")
    if ch:
        lines.append("")
        lines.append("It CHANGED since you turned it on here. What changed:")
        for k, word in (("changed", "changed"), ("added", "new"), ("removed", "removed")):
            for rel in ch[k]:
                lines.append(f"  {word}: {rel}")
        for k, items in ch["new_permissions"].items():
            lines.append(f"  NEW permission: {k}: {', '.join(items)}")
        if ch["helper_text_changed"]:
            lines.append("  The instructions for every helper changed.")
        if ch["diff"]:
            lines.append("")
            lines += ["  " + ln for ln in ch["diff"]]
            if ch["diff_cut"]:
                lines.append("  (the change is longer; read it in the folder)")
    lines.append("")
    lines.append("What it adds:")
    lines += [f"  {a}" for a in c["adds"]]
    lines.append("  Adds instructions for every helper (its skill).")
    perms = [f"  {k}: {', '.join(v)}" for k, v in c["permissions"].items() if v]
    lines.append(
        "The author says it uses:" if perms else "The author says it uses nothing outside its own folder."
    )
    lines += perms
    lines.append(
        "It runs code on this computer as you. orch runs exactly this version: a change needs a new yes."
    )
    return plain("\n".join(lines).replace("\t", "    "))


# ---------------------------------------------------------------- turn on


def helper_here() -> bool:
    from orch import tickets

    # an add-on from a link or made here runs without the helper's marker: its process never turns on another
    # one (orch's own add-ons, the dashboard first, run the person's clicks)
    caller = os.environ.get("ORCH_ADDON")
    foreign = bool(caller) and caller not in addons.SHIPPED_ADDONS and caller not in addons.CORE_ADDONS
    return bool(tickets.agent_tool() or os.environ.get("ORCH_RUN") or foreign)


HELPER_REFUSED = (
    "Only a person turns on an add-on made in this workspace. Ask them: Settings, Add-ons, Made here, "
    "Turn on (or put a card on your ticket with orch ask)."
)


def clash(root: Path, name: str) -> str | None:
    """Why this name cannot be turned on here: an add-on of orch, or one already on this computer (a link or
    another workspace). One name, one add-on per computer: `orch <name>` must mean one program."""
    if name in addons.RESERVED or name in addons.CORE_ADDONS or name in addons.SHIPPED_ADDONS:
        return f"{name} is the name of an add-on of orch. Give this one another name."
    other = _entry(name)
    if other is None or (
        isinstance(other.get("own"), dict) and _same_ws(other["own"].get("workspace"), root)
    ):
        return None
    where = (
        "another workspace"
        if isinstance(other.get("own"), dict)
        else "a link"
        if other.get("git")
        else "orch"
    )
    return f"An add-on named {name} is already on this computer (from {where}). Give this one another name."


def not_here(name: str) -> bool:
    """No add-on `name` for this workspace, when it is none made here (is_own is False): orch does not ship
    it, and this computer has none, or only one made in another workspace (ORCH-4743)."""
    if addons._is_path(name) or name in addons.CORE_ADDONS or name in addons.SHIPPED_ADDONS:
        return False
    e = _entry(name)
    return e is None or isinstance(e.get("own"), dict)


def turn_on(root: Path, name: str, yes: bool = False, expect: str | None = None) -> dict:
    """The person's yes: copy the folder into the guarded home, record the yes for this workspace on this
    computer, turn it on. `expect`: the content hash of the card the person read (refused when it differs)."""
    if helper_here():
        raise Refused(HELPER_REFUSED)
    c = card(root, name)
    problem = clash(root, name)
    if problem:
        raise Refused(problem)
    if expect is not None and expect != c["hash"]:
        raise Refused("This add-on changed since you read its card. Read it again.")
    _confirm(c, yes, expect)
    folder_path = folder(root, name)
    snap = addonsnap.snapshot(root, folder_path)
    if snap["hash"] != c["hash"]:  # changed between the card and the copy
        raise Refused("This add-on changed while orch copied it. Read its card again.")
    addonsnap.allow(addons.guarded_home_of(root), snap["hash"])
    old = _own_entry(root, name)
    entry = {
        "name": name,
        "source": snap["snapshot"],
        "version": c["version"],
        "approved": True,
        "hash": snap["hash"],
        "folder": f"{REL}/{name}",
        "own": {
            "workspace": str(Path(root).resolve()),
            "by": c["made"].get("by", ""),
            "commit": c["made"].get("commit", ""),
        },
    }
    reg = [e for e in addons.registry(ships_check=False) if e["name"] != name] + [entry]
    addons._save_registry(reg)
    addons.record_consent(root, name)
    addons._activate(root, name)
    a = addons.listed(root)
    if name in a:
        a[name]["source"] = {"own": f"{REL}/{name}"}
        addons._save_active(root, a)
    c["state"] = "on"
    c["again"] = old is not None
    return c


def _confirm(c: dict, yes: bool, expect: str | None) -> None:
    from orch import term

    text = card_text(c)
    if yes and expect is not None:
        print(text)
        return
    if not term.is_terminal(sys.stdin):
        # a file of the workspace names this code: --yes alone is no yes to it; the card's hash is
        err = Refused(
            f"{text}\n\nTo turn it on, read the card above, then run: "
            f"orch addon add {c['name']} --yes --expect {c['hash']}"
        )
        err.confirm = True
        raise err
    sys.stderr.write(text + "\nTurn it on here? [y/N] ")
    sys.stderr.flush()
    if sys.stdin.readline().strip().lower() not in ("y", "yes"):
        raise Refused("Not confirmed. Nothing was changed.")


def uninstall(root: Path, name: str) -> None:
    e = _entry(name)
    if e is None or not isinstance(e.get("own"), dict):
        raise Refused(f"{name} is not an add-on made in a workspace on this computer.")
    if name in addons.active(root):
        raise Refused(f"The {name} add-on is turned on here. Turn it off first: orch addon remove {name}")
    addons._save_registry([x for x in addons.registry(ships_check=False) if x["name"] != name])


# ---------------------------------------------------------------- how it runs


def manifest_of(e: dict) -> dict | None:
    """The manifest of an own entry of the add-on list, read from its copy; None when the copy is not where
    and what the person allowed."""
    own, h = e.get("own"), e.get("hash")
    if not isinstance(own, dict) or not isinstance(h, str) or not addonsnap.is_allowed(Path(e["source"]), h):
        return None
    base = Path(e["source"])
    try:
        m = addons.parse_manifest(base / addons.MANIFEST)
        check_light(m, e["name"], base)
    except Refused:
        return None
    m["own"] = {
        "workspace": own.get("workspace", ""),
        "by": own.get("by", ""),
        "commit": own.get("commit", ""),
    }
    m["script"] = str(base / RUN_FILE)
    m["python"] = sys.executable
    return m


def live_ok(root: Path, e: dict) -> bool:
    """The folder in the workspace is still exactly what the person said yes to (else off until a new yes)."""
    if not _same_ws((e.get("own") or {}).get("workspace"), root):
        return False
    try:
        return addonsnap.tree_hash(addonsnap.read_tree(folder(root, e["name"]))) == e.get("hash")
    except (Refused, OSError):
        return False


def changed_message(root: Path, name: str) -> str | None:
    e = _own_entry(root, name)
    if e is None or live_ok(root, e):
        return None
    return (
        f"{name} changed in this workspace since you turned it on, so it is off here until you say yes "
        "again. "
        f"Look at the change: Settings, Add-ons, Made here (or: orch addon add {name})."
    )


PAGE_FILE = re.compile(r"[a-z0-9][a-z0-9_-]{0,40}\.html")  # beside main.py, as in the view's contract
PAGE_MAX = 256 * 1024
_OUTSIDE = re.compile(
    r"""<(?:script|link|img|image|iframe|embed|object|video|audio|source)\b[^>]*?"""
    r"""\b(?:src|href|data)\s*=\s*["']?(?!data:|["'#$+])([^"'\s>]+)"""
    r"""|(?:@import\s+|url\(\s*)["']?((?:https?:)?//[^"'\s)]+)""",
    re.I,
)


def page_html(root: Path, name: str, file: str) -> str | None:
    """An own page or piece (ORCH-4744), exactly as the person said yes to. None: the add-on is not on
    here, its folder changed since, or there is no such file."""
    e = _own_entry(root, name) if addons.NAME_RE.match(name) and PAGE_FILE.fullmatch(file) else None
    if e is None or name not in addons.active(root) or manifest_of(e) is None:
        return None
    try:
        files = addonsnap.read_tree(folder(root, name))
    except (Refused, OSError):
        return None
    if addonsnap.tree_hash(files) != e.get("hash") or not 0 < len(files.get(file, b"")) <= PAGE_MAX:
        return None
    return files[file].decode("utf-8", "replace")


def _page_problem(files: dict[str, bytes], file: str) -> str | None:
    """What is wrong with an own page's file, in words for the helper who writes it."""
    data = files.get(file)
    if data is None:
        return f"there is no {file} beside main.py"
    if len(data) > PAGE_MAX:
        return f"{file} is {len(data) // 1024} KB: an own page is at most {PAGE_MAX // 1024} KB"
    text = data.decode("utf-8", "replace")
    if "orch.show(" not in text:
        return f"{file} never calls orch.show(...): it would get no data and not open"
    hit = _OUTSIDE.search(text)
    if hit:
        return f"{file} loads {plain(hit.group(1) or hit.group(2))[:80]}: put everything into the one file"
    return None


def env_for(root: Path, name: str) -> dict[str, str]:
    from orch import addongit

    env = {
        **os.environ,
        "ORCH_ADDON": name,
        "ORCH_ROOT": str(root),
        "ORCH_BIN": addons.orch_bin(),
    }
    return addongit.clean_env(env)


def try_run(root: Path, name: str, argv: list[str]) -> dict:
    """Run the LIVE folder's main.py once (for the helper who writes it): {exit, stdout, stderr, view_ok}.
    Turns nothing on; the output of a Home card, a ticket panel or the page is checked against the blocks."""
    m, files, _h = read_folder(root, name, words=False)
    cmd = [sys.executable, "-I", str(folder(root, name) / RUN_FILE), *argv]
    try:
        r = subprocess.run(
            cmd,
            cwd=root,
            env=env_for(root, name),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TRY_TIMEOUT,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return {
            "exit": None,
            "stdout": "",
            "stderr": "",
            "problem": f"it did not answer within {TRY_TIMEOUT} seconds",
        }
    out = {"exit": r.returncode, "stdout": r.stdout[-8000:], "stderr": r.stderr[-4000:]}
    if r.returncode == 2 and not r.stdout.strip():
        # a refusal says its words on stdout; argparse's usage error (an unknown command) only on stderr
        out["problem"] = "it did not take this command (exit 2 and no answer): check its name and arguments"
        return out
    place_args = [list(c["args"]) for c in m.get("home_card") or []] + [
        [x for x in p["args"] if x != "{ticket}"] for p in m.get("ticket_panel") or []
    ]
    plain = [x for x in argv if not x.startswith("t_")]
    is_page = argv[:1] == ["view"] and bool(m.get("dashboard"))
    if plain in place_args and r.returncode == 2 and _refused(r.stdout):
        pass  # ORCH-6918: the card or panel shows this sentence
    elif plain in place_args or is_page:
        out["view_ok"], problem = _view_check(r.stdout, plain in place_args, files)
        if problem:
            out["problem"] = problem
    elif "--json" in argv:
        try:
            json.loads(r.stdout)
        except ValueError:
            out["problem"] = "with --json it must print one JSON value"
    if r.returncode not in (0, 2) and "problem" not in out:
        out["problem"] = f"it ended with exit {r.returncode}"
    return out


def _refused(text: str) -> bool:
    try:
        v = json.loads(text)
    except ValueError:
        return False
    return isinstance(v, dict) and isinstance(v.get("error"), str) and bool(v["error"].strip())


PLACE_BLOCKS = ("stat", "list", "chart", "chips", "table", "headline", "meter", "board")
VIEW_BLOCKS = (  # every block of contracts/addon-view.schema.json
    *PLACE_BLOCKS,
    *("own", "split", "calendar", "timeline", "footnote", "settings", "radio", "flow"),
    *("contacts", "conversations", "workspaces"),
)
LAYOUTS = ("one", "two", "side")
ACCENTS = ("mint", "blue", "violet")
LOOKS = {"meter": ("bars", "dials"), "board": ("rows", "tiles", "bars", "dials")}
MAX_OWN = 4
MAX_DATA = 64 * 1024
_TARGET = re.compile(r"[a-z0-9][a-z0-9_.:-]{0,63}")


def _meters_problem(items: object, most: int) -> str | None:
    if not isinstance(items, list) or len(items) > most:
        return f"at most {most} levels"
    for m in items:
        if not (isinstance(m, dict) and isinstance(m.get("label"), str) and m["label"]):
            return "every level needs a label"
        v, top_ = m.get("value"), m.get("max", 100)
        if not (_number(v) and _number(top_) and top_ > 0):
            return f"{m['label']}: value and max are numbers, max above 0"
    return None


def _number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < float("inf")


def _button_problem(b: object, target: str) -> str | None:
    a = b.get("action") if isinstance(b, dict) else None
    if (
        not (isinstance(b, dict) and isinstance(b.get("label"), str))
        or not (a or b.get("link"))
        or not isinstance(a, (dict, type(None)))
    ):
        return "a button needs a label and an action"
    args = a.get("args") if isinstance(a, dict) else None
    if a and not (
        a.get("op") == "addon.act"
        and isinstance(args, dict)
        and re.fullmatch(r"[a-z][a-z-]{0,20}", str(args.get("verb")))
        and args.get("target") == target
    ):
        want = {"op": "addon.act", "args": {"verb": "...", "target": target}}
        return f"the button {b['label']} needs {json.dumps(want)}"
    c = b.get("confirm")
    if c is not None and not (isinstance(c, dict) and c.get("title") and c.get("lines")):
        return f"the button {b['label']}: confirm needs a title and lines (what will happen)"
    return None


def _kit_problem(b: dict) -> str | None:
    """What is wrong with a block of the building kit, in words for the helper who writes it."""
    t = b["type"]
    if t == "headline":
        return None if isinstance(b.get("title"), str) and b["title"] else "needs a title"
    if t == "own":
        return None if PAGE_FILE.fullmatch(str(b.get("file"))) else 'needs "file": the name of its .html file'
    if b.get("look", LOOKS[t][0]) not in LOOKS[t]:
        return f"has no look {b.get('look')}: {', '.join(LOOKS[t])}"
    if t == "meter":
        return _meters_problem(b.get("items"), 12)
    if not isinstance(b.get("items"), list) or len(b["items"]) > 30:
        return "needs items, at most 30"
    for i in b["items"]:
        if not (isinstance(i, dict) and isinstance(i.get("title"), str) and i["title"]):
            return "every item needs a title"
        if not (isinstance(i.get("state"), dict) and isinstance(i["state"].get("label"), str)):
            return f'{i["title"]} needs "state": {{"label": "Ready", "tone": "good"}}'
        problem = _meters_problem(i.get("meters", []), 6)
        if problem:
            return f"{i['title']}: {problem}"
        if i.get("actions") and not _TARGET.fullmatch(str(i.get("id"))):
            return f"{i['title']} has buttons, so it needs an id (lowercase letters, digits, dashes)"
        if not isinstance(i.get("actions", []), list):
            return f"{i['title']}: actions is a list of buttons"
        for a in i.get("actions", []):
            problem = _button_problem(a, i["id"])
            if problem:
                return f"{i['title']}: {problem}"
    return None


COLUMN_KEY = re.compile(r"[a-z_][a-z0-9_]{0,31}")  # as the page reads it (addon-view.schema.json)
COLUMN_TYPES = ("text", "number", "duration", "date", "tone")


def _said(d: object, key: str) -> bool:
    return isinstance(d, dict) and isinstance(d.get(key), str) and bool(d[key])


def _table_problem(b: dict) -> str | None:
    """What the page refuses in a table, in words for the helper who writes it (ORCH-6592)."""
    cols, rows = b.get("columns"), b.get("rows")
    if not isinstance(cols, list) or not 1 <= len(cols) <= 6:
        return "needs 1 to 6 columns"
    for c in cols:
        if not (
            isinstance(c, dict)
            and isinstance(c.get("key"), str)
            and COLUMN_KEY.fullmatch(c["key"])
            and isinstance(c.get("label"), str)
            and c.get("type") in COLUMN_TYPES
        ):
            return (
                'a column is {"key": "price", "label": "Price", "type": "number"}, '
                f"type one of {', '.join(COLUMN_TYPES)}"
            )
    if not isinstance(rows, list) or len(rows) > 100:
        return "needs rows, at most 100"
    if not all(isinstance(r, dict) and isinstance(r.get("cells"), dict) for r in rows):
        return 'a row is {"cells": {"price": 4.5}}, one value per column key'
    return None


def _look_problem(v: dict, files: dict[str, bytes] | None) -> str | None:
    """layout, accent, own page, own pieces and their data."""
    for k, known in (("layout", LAYOUTS), ("accent", ACCENTS)):
        if v.get(k, known[0]) not in known:
            return f"there is no {k} {v[k]}: {', '.join(known)}"
    own = [b["file"] for b in v["blocks"] if b["type"] == "own"]
    if len(own) > MAX_OWN:
        return f"at most {MAX_OWN} own pieces in one view"
    if "own_page" in v:
        if not PAGE_FILE.fullmatch(str(v["own_page"])):
            return "own_page is the name of its .html file beside main.py"
        if not v["blocks"]:
            return "an own page still needs blocks: they are shown when it does not open, and on the phone"
        own.append(v["own_page"])
    if "data" in v:
        try:
            size = len(json.dumps(v["data"], allow_nan=False).encode())
        except (ValueError, RecursionError):
            return "data holds a number that is not finite, or is nested too deep"
        if not isinstance(v["data"], dict) or size > MAX_DATA:
            return f"data is an object of at most {MAX_DATA // 1024} KB"
    for f in own if files is not None else []:
        problem = _page_problem(files, f)
        if problem:
            return problem
    return None


VIEW_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})")


def _view_check(
    text: str, place: bool = True, files: dict[str, bytes] | None = None
) -> tuple[bool, str | None]:
    """The shape the page draws (contracts/addon-view.schema.json), checked by the core without the page's
    code: a Home card or a ticket panel takes the PLACE_BLOCKS only. `files`: the add-on's folder."""
    try:
        v = json.loads(text)
    except ValueError:
        return False, "it must print one JSON view (orch.addon-view/1)"
    if not (
        isinstance(v, dict)
        and v.get("schema") == "orch.addon-view/1"
        and isinstance(v.get("generated_at"), str)
        and VIEW_TIME.fullmatch(v["generated_at"])
        and isinstance(v.get("blocks"), list)
        and len(v["blocks"]) <= 40
    ):
        return (
            False,
            'it must print {"schema": "orch.addon-view/1", "generated_at": "<UTC time>", "blocks": [...]}',
        )
    for i, b in enumerate(v["blocks"]):
        t = b.get("type") if isinstance(b, dict) else None
        if not isinstance(t, str):
            return False, f"block {i + 1} has no type"
        if place and t not in PLACE_BLOCKS:
            return (
                False,
                f"block {i + 1} is a {t}: a Home card or a ticket panel shows {', '.join(PLACE_BLOCKS)} only",
            )
        if t not in VIEW_BLOCKS:
            return False, f"block {i + 1}: there is no block {t}"
        if b.get("column", 1) not in (1, 2):
            return False, f"block {i + 1} ({t}): column is 1 or 2"
        if t in ("headline", "meter", "board", "own"):
            problem = _kit_problem(b)
            if problem:
                return False, f"block {i + 1} ({t}): {problem}"
        if t == "chart":
            labels, series = b.get("labels"), b.get("series")
            ok = (
                isinstance(labels, list)
                and 1 <= len(labels) <= 31
                and isinstance(series, list)
                and 1 <= len(series) <= 3
            )
            ok = ok and all(
                isinstance(x, dict) and isinstance(x.get("values"), list) and len(x["values"]) == len(labels)
                for x in series
            )
            if not ok:
                return (
                    False,
                    f"block {i + 1} (chart) needs labels and 1 to 3 series with one number per label",
                )
        if t == "table" and (problem := _table_problem(b)):
            return False, f"block {i + 1} (table): {problem}"
        if t in ("list", "chips") and not isinstance(b.get("items"), list):
            return False, f"block {i + 1} ({t}) needs items"
        if t == "list" and not _said(b, "title"):
            return False, f"block {i + 1} (list) needs a title"
        if t == "list" and not all(_said(x, "title") for x in b["items"]):
            return False, f"block {i + 1} (list): every item needs a title"
        if t == "chips" and not all(_said(x, "label") for x in b["items"]):
            return False, f"block {i + 1} (chips): every chip needs a label"
        if t == "stat" and not isinstance(b.get("label"), str):
            return False, f"block {i + 1} (stat) needs a label"
        if t == "stat" and not (_said(b, "value") or _number(b.get("value"))):
            return False, f"block {i + 1} (stat) needs a value: a number or text"
        if t == "stat" and len(str(b.get("value", ""))) > 60:
            return False, f"block {i + 1} (stat): the value is over 60 characters; put the rest in text"
        if re.search(r"<[A-Za-z!/]", json.dumps(b)):
            return False, f"block {i + 1} holds HTML: views are plain text"
        if re.search(r"[<>]", json.dumps(b)):
            return False, f'block {i + 1} holds < or >, which the page refuses: write "under" or "over"'
    problem = _look_problem(v, files)
    return problem is None, problem


# ---------------------------------------------------------------- orch addon new


CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _toml(text: str) -> str:
    """A TOML string with its quotes: JSON's escapes are TOML's too (control characters are refused)."""
    return json.dumps(text, ensure_ascii=False)


def _title(name: str, title: str | None) -> str:
    t = (title or name.replace("-", " ")).strip()
    return t[:1].upper() + t[1:24]


def scaffold(
    root: Path,
    name: str,
    from_skill: str | None = None,
    title: str | None = None,
    template: str | None = None,
) -> Path:
    """Write a light template (addontemplates: its first page) into .orch/own-addons/<name>/ (refused
    when it is there or the name is taken)."""
    if not addons.NAME_RE.match(name) or name in addons.RESERVED:
        raise Refused(
            f"'{name}' cannot be an add-on name: 2 to 32 lowercase letters, digits or dashes, "
            "not an orch command."
        )
    if name in addons.SHIPPED_ADDONS or name in addons.CORE_ADDONS:
        raise Refused(f"{name} is the name of an add-on of orch. Pick another name.")
    if title is not None and (not addons._text_ok(title, 24) or CONTROL.search(title)):
        raise Refused("The title is at most 24 plain characters.")
    if template is not None and template not in addontemplates.NAMES:
        raise Refused(f"There is no template {plain(template)}. Pick one: {', '.join(addontemplates.NAMES)}.")
    base = folder(root, name)
    if base.exists():
        raise Refused(f"{REL}/{name} is there already. Change it, or pick another name.")
    skill_line = ""
    if from_skill is not None:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", from_skill):
            raise Refused("--from-skill is the name of a skill folder in .agents/skills.")
        sk = Path(root) / ".agents" / "skills" / from_skill / "SKILL.md"
        if not sk.is_file():
            raise Refused(f"There is no skill {from_skill} here (.agents/skills/{from_skill}/SKILL.md).")
        skill_line = from_skill
    t = _title(name, title)
    files = {
        addons.MANIFEST: _MANIFEST.format(
            name=name,
            title=_toml(t),
            description=_toml(f"{t}: say in one sentence what it shows or does."),
        ),
        **addontemplates.files(template or addontemplates.DEFAULT, name, t, skill_line or "none"),
        "skill/SKILL.md": _SKILL.format(
            name=name,
            title=t,
            from_skill=f"\nIt was made from the skill `{skill_line}`: read "
            f"`.agents/skills/{skill_line}/SKILL.md` for how the tool itself works.\n"
            if skill_line
            else "",
            act=""
            if template == "plain"
            else f"    orch {name} act check --json -- <id>   # a button of its page; ids are in status\n",
        ),
        "skill/AGENTS-block.md": _BLOCK.format(name=name, title=t),
    }
    top(root).mkdir(parents=True, exist_ok=True)
    tmp = top(root) / f".{name}.new"
    if tmp.exists():
        shutil.rmtree(tmp)
    for rel, text in files.items():
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, base)
    return base


_MANIFEST = """# An add-on made in this workspace (orch.addon/1, the light kind: contracts/addon-manifest.md).
# One Python file (main.py, standard library only), run by orch's own Python. A person turns it on with one
# click (Settings, Add-ons, Made here); a change to any file here needs their yes again.
schema = "orch.addon/1"
orch_api = 1
name = "{name}"
version = "0.1.0"
description = {description}
run = "main"
skill = "skill"

[about]
group = "computer"
can = "Say what helpers can do with it (shown in Settings)"
until = "Say what helpers cannot do while it is off"

# Its page in the dashboard: drawn from the blocks `orch {name} view --json` prints.
[dashboard]
label = {title}
icon = "box"
order = 80

# What it uses outside its own folder (the person sees it before the yes; a new one is marked).
[permissions]
programs = []
network = []

# A card on Home, drawn from the blocks `orch {name} card --json` prints (stat, list, chart, chips, table,
# headline, meter, board).
[[home_card]]
title = {title}
args = ["card", "--json"]
size = "wide"
refresh = 120
"""

_SKILL = """---
name: orch-{name}
description: Use when a ticket needs {title}. Say what it reads and when helpers use it. Not for changes.
metadata:
  owner: "this workspace"
  status: "active"
---
# orch {name}

Made in this workspace (`.orch/own-addons/{name}/`).
{from_skill}
## Recipes

    orch {name} status --json      # the state now
{act}
## Rules
- Reading is always fine. Ask the person with orch ask before a command that changes something.
"""

_BLOCK = """## orch-{name}
{title} (made in this workspace): `orch {name} status`. Read `.agents/skills/orch-{name}/SKILL.md`.
"""
